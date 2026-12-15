package com.mixtranslation.agent.transport;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.mixtranslation.agent.core.SessionRepository;
import com.mixtranslation.agent.core.Workflow;
import com.mixtranslation.agent.model.MockReplyTargetModel;
import com.mixtranslation.agent.model.TranslationModel;
import com.mixtranslation.agent.protocol.Events.*;
import com.mixtranslation.agent.protocol.ProtocolCodec;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfSystemProperty;
import java.net.URI;
import java.net.http.*;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.ArrayList;
import java.util.Map;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import static org.junit.jupiter.api.Assertions.*;

/** Opt in with -Dscheduler.benchmark=true -Dtest=SchedulingBenchmarkTest test.
 * Exercises the actual loopback endpoints with fixed local delays, no paid API. */
@EnabledIfSystemProperty(named = "scheduler.benchmark", matches = "true")
class SchedulingBenchmarkTest {
    private static final int MESSAGES = 12, CHAT_MS = 250, DRAFT_MS = 20;
    private static final String TIME = "2026-12-15T12:00:00+08:00";
    private final ProtocolCodec codec = new ProtocolCodec();
    private final AtomicInteger active = new AtomicInteger(), peak = new AtomicInteger(), calls = new AtomicInteger();
    private final CountDownLatch entered = new CountDownLatch(3), release = new CountDownLatch(1);
    private URI base;

    private TranslationModel.Translation translate(String text, String target) {
        boolean chat = "zh-CN".equals(target);
        if (chat) {
            calls.incrementAndGet();
            peak.accumulateAndGet(active.incrementAndGet(), Math::max);
        }
        try {
            if (chat && text.startsWith("hold-")) {
                entered.countDown();
                if (!release.await(15, TimeUnit.SECONDS)) throw new IllegalStateException("Gate timed out");
            } else {
                Thread.sleep(chat ? CHAT_MS : DRAFT_MS);
            }
            return new TranslationModel.Translation("translated " + text, chat ? "en" : "zh-CN");
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException(e);
        } finally {
            if (chat) active.decrementAndGet();
        }
    }

    private ObjectNode envelope(String session, String id, String type, String request, Object data) {
        ObjectNode payload = (ObjectNode) codec.tree(data);
        payload.remove("metadata");
        return (ObjectNode) codec.tree(new Event("1.0", type, id, session, TIME, request, payload));
    }

    private HttpRequest post(String path, JsonNode body) {
        return HttpRequest.newBuilder(base.resolve(path)).timeout(Duration.ofSeconds(12))
                .header("Content-Type", "application/json")
                .POST(HttpRequest.BodyPublishers.ofString(body.toString())).build();
    }

    private HttpRequest chats(String session, int offset, int size) {
        var batch = codec.mapper().createObjectNode();
        var events = batch.putArray("events");
        for (int i = offset; i < offset + size; i++) {
            events.add(envelope(session, "event-" + i, "chat.observed", null,
                    new ChatObserved("m-" + i, 1, session + "-" + i, "A", null, "fixture", TIME, null, null)));
        }
        return size == 1 ? post("/events", events.get(0)) : post("/events/batch", batch);
    }

    private HttpRequest draft(String session) {
        String text = "吃饭愉快！";
        return post("/events", envelope(session, "draft", "draft.requested", "request",
                new DraftRequested("d", 1, text, Workflow.sha256(text), "zh-CN", null,
                        new ExplicitTarget(null, "en"), null)));
    }

    private JsonNode send(HttpClient client, HttpRequest request) throws Exception {
        var response = client.send(request, HttpResponse.BodyHandlers.ofString());
        assertEquals(200, response.statusCode());
        return codec.mapper().readTree(response.body());
    }

    private static double elapsedMs(long start) {
        return Math.round((System.nanoTime() - start) / 1000.0) / 1000.0;
    }

    private record Measurement(int httpRequests, int modelCalls, int peakConcurrency, double elapsedMs,
                               int feedMessages, boolean feedOrdered) {}

    private Measurement measure(HttpClient client, String session, int size) throws Exception {
        var requests = new ArrayList<HttpRequest>();
        for (int i = 0; i < MESSAGES; i += size) requests.add(chats(session, i, size));
        assertEquals(0, active.get());
        peak.set(0);
        calls.set(0);
        var results = codec.mapper().createArrayNode();
        long start = System.nanoTime();
        for (var request : requests) {
            var body = send(client, request);
            if (size == 1) results.add(body);
            else body.required("results").forEach(results::add);
        }
        double elapsed = elapsedMs(start);
        // Polling and verification are outside the measured request/response interval.
        var feed = send(client, HttpRequest.newBuilder(base.resolve("/translations?session_id=" + session + "&after=0"))
                .timeout(Duration.ofSeconds(3)).GET().build()).required("events");
        assertEquals(MESSAGES, calls.get());
        assertEquals(size, peak.get());
        assertEquals(MESSAGES, feed.size());
        assertEquals(results, feed);
        for (int i = 0; i < MESSAGES; i++) {
            assertEquals("m-" + i, feed.get(i).at("/payload/source_message_id").asText());
            assertEquals("ready", feed.get(i).at("/payload/status").asText());
        }
        return new Measurement(requests.size(), calls.get(), peak.get(), elapsed, feed.size(), true);
    }

    private double draftUnderLoad(HttpClient client) throws Exception {
        var request = draft("hold");
        var chats = client.sendAsync(chats("hold", 0, 3), HttpResponse.BodyHandlers.ofString());
        double elapsed;
        try {
            assertTrue(entered.await(4, TimeUnit.SECONDS), "All chat slots must be busy");
            long start = System.nanoTime();
            var proposal = send(client, request);
            elapsed = elapsedMs(start);
            assertEquals("ready", proposal.at("/payload/status").asText());
            assertEquals("en", proposal.at("/payload/target/language").asText());
            assertEquals(3, active.get());
            assertFalse(chats.isDone());
        } finally { release.countDown(); }
        var completed = chats.get(4, TimeUnit.SECONDS);
        assertEquals(200, completed.statusCode());
        assertEquals(3, codec.mapper().readTree(completed.body()).required("results").size());
        return elapsed;
    }

    @Test void compareSequentialAndBatchedLoopbackThroughput() throws Exception {
        var workflow = new Workflow(codec, new SessionRepository(), this::translate,
                "zh-CN", 32, 12000, new MockReplyTargetModel());
        try (var server = new LocalEventServer(0, codec, workflow); var client = HttpClient.newHttpClient()) {
            server.start();
            base = URI.create("http://127.0.0.1:" + server.port());
            // Warm both routes and the draft path with separate, unmeasured facts.
            send(client, chats("warm", 0, 1));
            send(client, chats("warm", 1, 3));
            send(client, draft("warm"));
            var serial = measure(client, "sequential", 1);
            var parallel = measure(client, "batched", 3);
            double draftMs = draftUnderLoad(client);
            var report = Map.of("provider", "local_simulated", "messages_per_run", MESSAGES,
                    "chat_delay_ms", CHAT_MS, "draft_delay_ms", DRAFT_MS,
                    "sequential", serial, "batched", parallel,
                    "speedup", Math.round(serial.elapsedMs() / parallel.elapsedMs() * 1000.0) / 1000.0,
                    "draft_with_three_chats_blocked_ms", draftMs);
            Path output = Path.of("target", "scheduler-benchmark.json");
            Files.createDirectories(output.getParent());
            Files.writeString(output, codec.mapper().writerWithDefaultPrettyPrinter().writeValueAsString(report) + "\n");
            System.out.println(codec.mapper().writeValueAsString(report));
        }
    }
}
