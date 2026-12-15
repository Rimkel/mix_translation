package com.mixtranslation.agent.transport;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.mixtranslation.agent.core.SessionRepository;
import com.mixtranslation.agent.core.Workflow;
import com.mixtranslation.agent.model.MockReplyTargetModel;
import com.mixtranslation.agent.model.MockTranslationModel;
import com.mixtranslation.agent.model.TranslationModel;
import com.mixtranslation.agent.model.TranslationModel.Translation;
import com.mixtranslation.agent.model.TranslationRequest;
import com.mixtranslation.agent.protocol.Events.*;
import com.mixtranslation.agent.protocol.ProtocolCodec;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import java.io.IOException;
import java.net.URI;
import java.net.http.*;
import java.time.Duration;
import java.util.List;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicInteger;
import static org.junit.jupiter.api.Assertions.*;

/** Loopback requests with a controllable provider. No network model or latency assumptions. */
class TranslationSchedulingTest {
    private static final String TIME = "2026-12-15T12:00:00+08:00";
    private final ProtocolCodec codec = new ProtocolCodec();
    private final SessionRepository repository = new SessionRepository();
    private final HttpClient client = HttpClient.newHttpClient();
    private final CountDownLatch release = new CountDownLatch(1);
    private LocalEventServer server;

    private void start(TranslationModel model) throws IOException {
        server = new LocalEventServer(0, codec, new Workflow(codec, repository, model,
                "zh-CN", 32, 12000, new MockReplyTargetModel()));
        server.start();
    }

    @AfterEach void close() {
        release.countDown();
        if (server != null) server.close();
        client.close();
    }

    private void hold() {
        try {
            if (!release.await(15, TimeUnit.SECONDS)) throw new IllegalStateException("Gate timed out");
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException(e);
        }
    }

    private Event event(String type, String id, String session, String request, Object data) {
        ObjectNode payload = (ObjectNode) codec.tree(data);
        payload.remove("metadata");
        return new Event("1.0", type, id, session, TIME, request, payload);
    }

    private Event chat(String session, String id, String message, int revision, String text) {
        return event("chat.observed", id, session, null,
                new ChatObserved(message, revision, text, "A", null, "fixture", TIME, null, null));
    }

    private Event chat(String id) { return chat("s", id, id, 1, id); }

    private Event ocr(String id, String text) {
        return event("chat.observed", id, "s", null,
                new ChatObserved(id, 1, text, null, null, "ocr", TIME, .98, null));
    }

    private Event draft() {
        return draft("draft", new ExplicitTarget(null, "en"));
    }

    private Event draft(String id, ExplicitTarget choice) {
        String text = "吃饭愉快！";
        return event("draft.requested", id, "s", "r-" + id, new DraftRequested("d", 1, text,
                Workflow.sha256(text), "zh-CN", null, choice, null));
    }

    private HttpRequest.Builder request(String path) {
        return HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + server.port() + path))
                .timeout(Duration.ofSeconds(12));
    }

    private CompletableFuture<HttpResponse<String>> post(String path, String body) {
        return client.sendAsync(request(path).header("Content-Type", "application/json")
                .POST(HttpRequest.BodyPublishers.ofString(body)).build(), HttpResponse.BodyHandlers.ofString());
    }

    private CompletableFuture<HttpResponse<String>> single(Event input) {
        return post("/events", codec.write(input));
    }

    private CompletableFuture<HttpResponse<String>> batch(Event... inputs) {
        var body = codec.mapper().createObjectNode();
        var events = body.putArray("events");
        for (Event input : inputs) events.add(codec.tree(input));
        return post("/events/batch", body.toString());
    }

    private JsonNode ok(CompletableFuture<HttpResponse<String>> pending) throws Exception {
        var response = pending.get(3, TimeUnit.SECONDS);
        assertEquals(200, response.statusCode(), response.body());
        return codec.mapper().readTree(response.body());
    }

    private JsonNode get(String path) throws Exception {
        return ok(client.sendAsync(request(path).GET().build(), HttpResponse.BodyHandlers.ofString()));
    }

    private JsonNode feed(String session) throws Exception {
        return get("/translations?session_id=" + session + "&after=0").required("events");
    }

    @Test void ocrNamesReachDraftWhileOwnRepliesSkipBothHttpAndFeed() throws Exception {
        start(new MockTranslationModel());
        var mine = ocr("mine", "我： Hello!");
        var results = ok(batch(ocr("a", "Mia: I'm going to eat dinner."), mine,
                ocr("b", "ユキ：もう寝ます。おやすみ！"))).required("results");
        assertEquals("en", results.at("/0/payload/detected_source_language").asText());
        assertTrue(results.get(1).isNull());
        assertEquals("ja", results.at("/2/payload/detected_source_language").asText());
        assertEquals(204, single(mine).get(3, TimeUnit.SECONDS).statusCode());
        var first = ok(single(draft("meal", null))).required("payload");
        assertEquals(3, first.path("context_version").asInt());
        assertEquals("a", first.at("/target/message_id").asText());
        assertEquals("Mia", first.at("/target/author_hint").asText());
        assertEquals("Enjoy your meal!", first.path("translated_text").asText());
        assertEquals(204, single(ocr("own-reply", "我: Enjoy your meal!")).get(3, TimeUnit.SECONDS).statusCode());
        var bedtime = event("draft.requested", "bedtime", "s", "request-bedtime",
                new DraftRequested("d2", 1, "晚安", Workflow.sha256("晚安"), "zh-CN", null, null, null));
        var second = ok(single(bedtime)).required("payload");
        assertEquals("ユキ", second.at("/target/author_hint").asText());
        assertEquals("ja", second.at("/target/language").asText());
        assertEquals("おやすみなさい", second.path("translated_text").asText());
        assertEquals(4, second.path("context_version").asInt());
        assertEquals(204, single(ocr("own-reply2", "我: おやすみなさい")).get(3, TimeUnit.SECONDS).statusCode());
        assertEquals(2, feed("s").size());
        assertEquals("b", feed("s").at("/1/payload/source_message_id").asText());
    }

    @Test void threeBusyChatWorkersLeaveCapacityForDraftResultAndHealth() throws Exception {
        var entered = new CountDownLatch(3);
        start((text, target) -> {
            if ("zh-CN".equals(target)) {
                entered.countDown();
                hold();
            }
            return new Translation("translated " + text, "en");
        });
        var chats = batch(chat("one"), chat("two"), chat("three"));
        try {
            assertTrue(entered.await(3, TimeUnit.SECONDS), "All three model calls must overlap");
            assertEquals("ok", get("/health").path("status").asText());
            assertEquals(0, feed("s").size());
            var proposal = ok(single(draft()));
            assertEquals("ready", proposal.at("/payload/status").asText());
            assertEquals("en", proposal.at("/payload/target/language").asText());
            assertEquals(3, proposal.at("/payload/context_version").asInt());
            var ack = event("draft.result", "result", "s", "r",
                    new DraftResult("d", 1, "applied", "verified", null));
            assertEquals(204, single(ack).get(3, TimeUnit.SECONDS).statusCode());
            assertEquals(1, repository.results("s").size());
            assertFalse(chats.isDone());
        } finally { release.countDown(); }
        var results = ok(chats).required("results");
        assertEquals(3, results.size());
        assertEquals(results, feed("s"));
        for (int i = 0; i < results.size(); i++) {
            assertEquals("ready", results.get(i).at("/payload/status").asText());
            assertEquals(List.of("one", "two", "three").get(i),
                    results.get(i).at("/payload/source_message_id").asText());
        }
    }

    @Test void slowHeadCannotReorderFeedOrExposeFutureFactsToEarlierTranslations() throws Exception {
        var calls = new ConcurrentHashMap<String, TranslationRequest>();
        var entered = new CountDownLatch(3);
        start(new TranslationModel() {
            @Override public Translation translate(String text, String target) {
                throw new AssertionError("Contextual translation required");
            }
            @Override public Translation translate(TranslationRequest input) {
                calls.put(input.text(), input);
                entered.countDown();
                if ("one".equals(input.text())) hold();
                return new Translation("translated " + input.text(), "en");
            }
        });
        var future = batch(chat("one"), chat("two"), chat("three"));
        try {
            assertTrue(entered.await(3, TimeUnit.SECONDS));
            assertEquals(0, feed("s").size());
            assertTrue(calls.get("one").context().isEmpty());
            assertEquals(1, calls.get("two").contextVersion());
            assertEquals(List.of("one", "two"), calls.get("three").context().stream()
                    .map(TranslationRequest.ContextMessage::messageId).toList());
        } finally { release.countDown(); }
        var results = ok(future).required("results");
        assertEquals(results, feed("s"));
        assertEquals("one", results.at("/0/payload/source_message_id").asText());
        assertEquals("three", results.at("/2/payload/source_message_id").asText());
    }

    @Test void overlappingRetrySharesOneResultWhileConflictingInputFailsImmediately() throws Exception {
        var entered = new CountDownLatch(1);
        var sibling = new CountDownLatch(1);
        var calls = new AtomicInteger();
        start((text, target) -> {
            if ("one".equals(text)) {
                calls.incrementAndGet();
                entered.countDown();
                hold();
            } else sibling.countDown();
            return new Translation("translated " + text, "en");
        });
        var original = single(chat("one"));
        assertTrue(entered.await(3, TimeUnit.SECONDS));
        var retry = batch(chat("one"), chat("two"));
        try {
            assertTrue(sibling.await(3, TimeUnit.SECONDS), "Retry arrived while original was in flight");
            var conflict = single(chat("s", "one", "one", 1, "different"));
            assertEquals(409, conflict.get(3, TimeUnit.SECONDS).statusCode());
            assertFalse(original.isDone());
        } finally { release.countDown(); }
        var output = ok(original);
        assertEquals(output, ok(retry).at("/results/0"));
        assertEquals(output, ok(single(chat("one"))));
        assertEquals(1, calls.get());
        assertEquals(2, feed("s").size());
        assertEquals(2, repository.version("s"));
    }

    @Test void lateOldLanguageCannotOverwriteNewRevisionAndStaleInputKeepsItsSlot() throws Exception {
        var entered = new CountDownLatch(2);
        var count = new AtomicInteger();
        start((text, target) -> {
            count.incrementAndGet();
            entered.countDown();
            if ("before".equals(text)) hold();
            return new Translation("translated " + text, "before".equals(text) ? "en" : "ja");
        });
        Event old = chat("s", "e1", "m", 1, "before");
        Event updated = chat("s", "e2", "m", 2, "after");
        Event stale = chat("s", "e3", "m", 1, "before");
        var future = batch(old, updated, stale);
        try {
            assertTrue(entered.await(3, TimeUnit.SECONDS));
            assertEquals(2, repository.version("s"));
            assertEquals(0, feed("s").size());
        } finally { release.countDown(); }
        var results = ok(future).required("results");
        assertEquals(3, results.size());
        assertEquals("ready", results.at("/0/payload/status").asText());
        assertEquals("ready", results.at("/1/payload/status").asText());
        assertTrue(results.get(2).isNull());
        assertEquals(204, single(stale).get(3, TimeUnit.SECONDS).statusCode());
        assertEquals(2, count.get());
        assertEquals("en", repository.snapshot("s", "e1", 10, 1000).messages().getFirst().language());
        assertEquals("ja", repository.snapshot("s", null, 10, 1000).messages().getFirst().language());
        var shown = feed("s");
        assertEquals(2, shown.get(shown.size()-1).at("/payload/source_revision").asInt());
    }

    @Test void aDifferentSessionDoesNotWaitForTheFirstSessionsFeed() throws Exception {
        var entered = new CountDownLatch(1);
        start((text, target) -> {
            if ("slow".equals(text)) {
                entered.countDown();
                hold();
            }
            return new Translation("translated " + text, "en");
        });
        var blocked = single(chat("slow"));
        try {
            assertTrue(entered.await(3, TimeUnit.SECONDS));
            var other = ok(single(chat("other", "slow", "slow", 1, "fast")));
            assertEquals("other", other.path("session_id").asText());
            assertEquals(other, feed("other").get(0));
            assertEquals(0, feed("s").size());
            assertFalse(blocked.isDone());
        } finally { release.countDown(); }
        assertEquals(ok(blocked), feed("s").get(0));
    }

    @Test void aSlowDraftRetainsItsVersionWhileIncomingChatContinues() throws Exception {
        var entered = new CountDownLatch(1);
        start((text, target) -> {
            if ("en".equals(target)) {
                entered.countDown();
                hold();
            }
            return new Translation("translated " + text, "en");
        });
        ok(single(chat("one")));
        var proposal = single(draft());
        try {
            assertTrue(entered.await(3, TimeUnit.SECONDS));
            assertEquals("ready", ok(single(chat("two"))).at("/payload/status").asText());
            assertEquals(2, repository.version("s"));
            assertEquals(2, feed("s").size());
        } finally { release.countDown(); }
        assertEquals(1, ok(proposal).at("/payload/context_version").asInt());
    }

    @Test void providerFailureIsScopedToItsOwnSlotAndRetryDoesNotReissueTheBatch() throws Exception {
        var calls = new AtomicInteger();
        start((text, target) -> {
            calls.incrementAndGet();
            if ("two".equals(text)) throw new IllegalStateException("sensitive-provider-detail");
            return new Translation("translated " + text, "en");
        });
        Event[] inputs = {chat("one"), chat("two"), chat("three")};
        var results = ok(batch(inputs)).required("results");
        assertEquals("ready", results.at("/0/payload/status").asText());
        assertEquals("MODEL_ERROR", results.at("/1/payload/error/code").asText());
        assertEquals("ready", results.at("/2/payload/status").asText());
        assertFalse(results.toString().contains("sensitive-provider-detail"));
        assertEquals(results, ok(batch(inputs)).required("results"));
        assertEquals(results, feed("s"));
        assertEquals(3, calls.get());
    }

    @Test void malformedBatchesCannotPartiallyImportValidPrefix() throws Exception {
        var calls = new AtomicInteger();
        start((text, target) -> {
            calls.incrementAndGet();
            return new Translation("ok", "en");
        });
        for (Event[] invalid : List.of(new Event[0], new Event[]{chat("first"), draft()},
                new Event[]{chat("first"), chat("other", "second", "m2", 1, "second")},
                new Event[]{chat("first"), chat("second"), chat("third"), chat("fourth")})) {
            assertEquals(400, batch(invalid).get(3, TimeUnit.SECONDS).statusCode());
        }
        assertEquals(0, calls.get());
        assertEquals(0, repository.version("s"));
        assertEquals(0, repository.version("other"));
        var result = ok(batch(chat("first"))).required("results");
        assertEquals(1, result.size());
        assertEquals("ready", result.at("/0/payload/status").asText());
        assertEquals(1, calls.get());
    }

    @Test void duplicateIdsInTheSameBatchArePreflightedAndCoalesced() throws Exception {
        var calls = new AtomicInteger();
        start((text, target) -> {
            calls.incrementAndGet();
            return new Translation("ok", "en");
        });
        var original = chat("id");
        var conflict = chat("s", "id", "id", 1, "different");
        assertEquals(409, batch(original, conflict).get(3, TimeUnit.SECONDS).statusCode());
        var overflow = chat("out-of-range");
        ((ObjectNode) overflow.payload()).put("revision", 2147483648L);
        var invalid = codec.mapper().createObjectNode();
        invalid.putArray("events").add(codec.tree(original)).add(codec.tree(overflow));
        assertEquals(400, post("/events/batch", invalid.toString()).get(3, TimeUnit.SECONDS).statusCode());
        assertEquals(0, calls.get());
        assertEquals(0, repository.version("s"));
        var results = ok(batch(original, original)).required("results");
        assertEquals(2, results.size());
        assertEquals(results.get(0), results.get(1));
        assertEquals(1, calls.get());
        assertEquals(1, feed("s").size());
    }

    @Test void overloadedLaneStillServesCachedResultsAndNewIdsCanBeRetried() throws Exception {
        var calls = new AtomicInteger();
        var entered = new CountDownLatch(2);
        start((text, target) -> {
            if (calls.incrementAndGet() > 1) {
                entered.countDown();
                hold();
            }
            return new Translation("ok", "zh-CN");
        });
        var choice = new ExplicitTarget(null, "en");
        var cached = draft("cached", choice);
        var previous = ok(single(cached));
        var retry = draft("retry", choice);
        var a = single(draft("a", choice));
        var b = single(draft("b", choice));
        try {
            assertTrue(entered.await(3, TimeUnit.SECONDS));
            var refused = single(retry).get(3, TimeUnit.SECONDS);
            assertEquals(503, refused.statusCode());
            assertEquals("scheduler_busy", codec.mapper().readTree(refused.body()).at("/error/code").asText());
            assertEquals(previous, ok(single(cached)));
            assertEquals(3, calls.get());
        } finally { release.countDown(); }
        ok(a);
        ok(b);
        assertEquals("ready", ok(single(retry)).at("/payload/status").asText());
        assertEquals(4, calls.get());
    }

    @Test void conflictAtEndOfBatchDoesNotClaimEarlierIds() throws Exception {
        var calls = new AtomicInteger();
        start((text, target) -> {
            calls.incrementAndGet();
            return new Translation("ok", "en");
        });
        ok(single(chat("accepted")));
        var conflict = chat("s", "accepted", "accepted", 1, "different");
        assertEquals(409, batch(chat("first"), conflict).get(3, TimeUnit.SECONDS).statusCode());
        assertEquals(1, calls.get());
        assertEquals(1, repository.version("s"));
        assertEquals("ready", ok(single(chat("first"))).at("/payload/status").asText());
        assertEquals(2, calls.get());
    }

    @Test void pendingLanguageNeverAuthorizesAnAutomaticReply() throws Exception {
        var entered = new CountDownLatch(1);
        start((text, target) -> {
            if ("zh-CN".equals(target)) {
                entered.countDown();
                hold();
            }
            return new Translation("translated " + text, "en");
        });
        var chat = single(chat("s", "e", "meal", 1, "I am going to eat dinner."));
        try {
            assertTrue(entered.await(3, TimeUnit.SECONDS));
            assertEquals("needs_selection", ok(single(draft("auto", null))).at("/payload/status").asText());
            var pending = ok(single(draft("target", new ExplicitTarget("meal", null))));
            assertEquals("needs_selection", pending.at("/payload/status").asText());
            assertTrue(pending.at("/payload/translated_text").isNull());
        } finally { release.countDown(); }
        ok(chat);
        assertEquals("en", ok(single(draft("after", null))).at("/payload/target/language").asText());
    }

    @Test void interruptedDraftWaitersCannotExhaustTheQueueOrLoseAnEventId() throws Exception {
        var entered = new CountDownLatch(2);
        var workflow = new Workflow(codec, repository, (text, target) -> {
            entered.countDown();
            hold();
            return new Translation("ready", "zh-CN");
        }, "zh-CN", 32, 12000, new MockReplyTargetModel());
        var choice = new ExplicitTarget(null, "en");
        var a = draft("a", choice);
        var b = draft("b", choice);
        var c = draft("c", choice);
        try (var scheduler = new TranslationScheduler(workflow, codec, (id, text) -> {}, 3);
             var pool = Executors.newVirtualThreadPerTaskExecutor()) {
            var exited = new CountDownLatch(2);
            var one = pool.submit(() -> {
                try { return scheduler.execute(List.of(a)); }
                finally { exited.countDown(); }
            });
            var two = pool.submit(() -> {
                try { return scheduler.execute(List.of(b)); }
                finally { exited.countDown(); }
            });
            try {
                assertTrue(entered.await(3, TimeUnit.SECONDS));
                one.cancel(true);
                two.cancel(true);
                assertTrue(exited.await(3, TimeUnit.SECONDS));
                assertThrows(TranslationScheduler.Busy.class, () -> scheduler.execute(List.of(c)));
            } finally { release.countDown(); }
            assertNotNull(scheduler.execute(List.of(a)).getFirst());
            assertNotNull(scheduler.execute(List.of(b)).getFirst());
            assertNotNull(scheduler.execute(List.of(c)).getFirst());
        }
    }

    @Test void failedPublicationDoesNotStrandLaterEventsOrRunTheModelTwice() throws Exception {
        var calls = new AtomicInteger();
        var published = new AtomicInteger();
        var workflow = new Workflow(codec, repository, (text, target) -> {
            calls.incrementAndGet();
            return new Translation("ok", "en");
        }, "zh-CN", 32, 12000, new MockReplyTargetModel());
        try (var scheduler = new TranslationScheduler(workflow, codec, (id, text) -> {
            if (published.getAndIncrement() == 0) throw new IllegalStateException("failed publication");
        }, 3)) {
            assertTimeoutPreemptively(Duration.ofSeconds(3), () -> {
                assertThrows(ExecutionException.class, () -> scheduler.execute(List.of(chat("a"), chat("b"))));
                assertNotNull(scheduler.execute(List.of(chat("b"))).getFirst());
                assertThrows(ExecutionException.class, () -> scheduler.execute(List.of(chat("a"))));
            });
            assertEquals(2, calls.get());
            assertEquals(2, published.get());
        }
    }
}
