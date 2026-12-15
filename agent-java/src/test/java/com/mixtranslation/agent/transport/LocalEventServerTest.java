package com.mixtranslation.agent.transport;

import com.fasterxml.jackson.databind.JsonNode;
import com.mixtranslation.agent.core.SessionRepository;
import com.mixtranslation.agent.core.Workflow;
import com.mixtranslation.agent.model.MockReplyTargetModel;
import com.mixtranslation.agent.model.MockTranslationModel;
import com.mixtranslation.agent.model.TranslationModel;
import com.mixtranslation.agent.protocol.Events.*;
import com.mixtranslation.agent.protocol.ProtocolCodec;
import org.junit.jupiter.api.*;
import java.net.URI;
import java.net.Socket;
import java.net.SocketException;
import java.net.http.*;
import java.io.ByteArrayOutputStream;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.*;
import java.util.concurrent.*;
import static org.junit.jupiter.api.Assertions.*;

class LocalEventServerTest {
    private static final String TIME = "2026-11-01T12:00:00+08:00";
    final ProtocolCodec codec = new ProtocolCodec();
    final SessionRepository repository = new SessionRepository();
    HttpClient client;
    LocalEventServer server;
    String base;
    @BeforeEach void start() throws Exception { start(new MockTranslationModel()); }
    private void start(TranslationModel model) throws Exception {
        client = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(2)).build();
        server = new LocalEventServer(0, codec, new Workflow(codec, repository, model, "zh-CN", 32, 12000,
                new MockReplyTargetModel()), 2);
        server.start(); base = "http://127.0.0.1:" + server.port();
    }
    @AfterEach void stop() { server.close(); client.close(); }
    private Event event(String type, String id, String session, String request, Object payload) {
        var node = codec.tree(payload).deepCopy();
        if (node.has("metadata") && node.get("metadata").isNull())
            ((com.fasterxml.jackson.databind.node.ObjectNode) node).remove("metadata");
        return new Event("1.0", type, id, session, TIME, request, node);
    }
    private Event chat(String id, String session, String text) {
        return event("chat.observed", id, session, null, new ChatObserved("m-" + id, 1, text, "A", null, "fixture", TIME, null, null));
    }
    private Event draft(String id, String cutoff) {
        String text = "吃饭愉快！";
        return event("draft.requested", id, "s", "r-" + id,
                new DraftRequested("draft-1", 1, text, Workflow.sha256(text), "zh-CN", cutoff,
                        new ExplicitTarget("m-one", "en"), null));
    }
    private HttpResponse<String> post(Event event) throws Exception { return post(codec.write(event).getBytes(StandardCharsets.UTF_8), "application/json"); }
    private HttpResponse<String> post(byte[] data, String media) throws Exception {
        return client.send(HttpRequest.newBuilder(URI.create(base + "/events")).timeout(Duration.ofSeconds(4))
                .header("Content-Type", media).POST(HttpRequest.BodyPublishers.ofByteArray(data)).build(), HttpResponse.BodyHandlers.ofString());
    }
    private HttpResponse<String> get(String path) throws Exception {
        return client.send(HttpRequest.newBuilder(URI.create(base + path)).timeout(Duration.ofSeconds(3)).GET().build(), HttpResponse.BodyHandlers.ofString());
    }
    private JsonNode json(HttpResponse<String> response) throws Exception { return codec.mapper().readTree(response.body()); }

    @Test void observationTranslationAndDraftResultTraverseRealHttp() throws Exception {
        var health = get("/health"); assertEquals(200, health.statusCode()); assertEquals(server.instanceId(), json(health).path("instance_id").asText());
        var observed = post(chat("one", "s", "I am going to eat dinner."));
        assertEquals(200, observed.statusCode());
        Event translated = codec.read(observed.body());
        assertEquals("chat.translated", translated.type());
        var feed = json(get("/translations?session_id=s&after=0"));
        assertEquals(1, feed.path("events").size()); assertEquals(1, feed.path("cursor").asInt());
        assertEquals(translated.eventId(), feed.path("events").get(0).path("event_id").asText());
        var proposed = post(draft("draft-event", "one")); assertEquals(200, proposed.statusCode());
        var p = codec.read(proposed.body());
        assertEquals("Enjoy your meal!", p.payload().path("translated_text").asText());
        assertEquals("r-draft-event", p.requestId());
        var result = event("draft.result", "result", "s", "r-draft-event", new DraftResult("draft-1", 1, "applied", "verified", null));
        assertEquals(204, post(result).statusCode());
        assertEquals(1, repository.results("s").size());
        assertEquals(0, json(get("/translations?session_id=s&after=1")).path("events").size());
    }
    @Test void retryReturnsIdenticalProposalAndDoesNotDuplicateFeed() throws Exception {
        Event input = chat("one", "s", "I am going to eat dinner.");
        var first = post(input); var second = post(input);
        assertEquals(first.body(), second.body());
        assertEquals(1, json(get("/translations?session_id=s&after=0")).path("events").size());
        Event request = draft("d", "one");
        assertEquals(post(request).body(), post(request).body());
    }
    @Test void quickSessionIsBoundToHealthInstanceAndNeverBecomesAFeed() throws Exception {
        String session = "quick-" + json(get("/health")).path("instance_id").asText();
        var draft = new DraftRequested("draft-1", 1, "晚安", Workflow.sha256("晚安"), "zh-CN", null,
                new ExplicitTarget(null, "ko"), null);
        assertEquals(200, post(chat("chat", "live", "Hello!")).statusCode());
        var stale = post(event("draft.requested", "d", "quick-old", "r", draft));
        assertEquals(409, stale.statusCode());
        assertEquals("instance_changed", json(stale).at("/error/code").asText());
        assertEquals(400, post(chat("wrong-mode", session, "Hello!")).statusCode());
        var input = event("draft.requested", "d", session, "r", draft);
        var response = post(input);
        assertEquals(200, response.statusCode());
        assertEquals(response.body(), post(input).body());
        var proposal = codec.payload(codec.read(response.body()), DraftProposed.class);
        assertEquals("잘 자요!", proposal.translatedText());
        assertEquals(0, proposal.contextVersion());
        assertEquals(new Target(null, null, "ko"), proposal.target());
        assertTrue(proposal.evidenceMessageIds().isEmpty());
        assertTrue(json(get("/translations?session_id=" + session)).path("events").isEmpty());
    }
    @Test void ocrPreparationAuditAndRejectedRevisionTraverseHttpAndDisplayFeed() throws Exception {
        String raw = "  Ｈｅｌｌｏ！  ";
        var observed = event("chat.observed", "ocr-e1", "s", null,
                new ChatObserved("ocr-message", 1, raw, "Ａ", "party", "ocr", TIME, 0.4, null));
        var first = post(observed);
        assertEquals(200, first.statusCode());
        var output = codec.read(first.body());
        assertEquals("ready", output.payload().path("status").asText());
        var audit = output.payload().path("metadata").path("input_processing");
        assertEquals("normalized", audit.path("status").asText());
        assertEquals("Hello!", audit.path("effective_text").asText());
        assertEquals(Workflow.sha256(raw), audit.path("original_text_sha256").asText());
        assertEquals(first.body(), post(observed).body());
        var feed = json(get("/translations?session_id=s&after=0"));
        assertEquals(1, feed.path("events").size());
        assertEquals(audit, feed.path("events").get(0).path("payload").path("metadata").path("input_processing"));
        var corrected = event("chat.observed", "ocr-e2", "s", null,
                new ChatObserved("ocr-message", 2, "\uFFFD", "Ａ", "party", "ocr", TIME, null, null));
        var rejected = post(corrected);
        assertEquals(200, rejected.statusCode(), "A valid event with unreadable text returns a structured business failure");
        var failed = codec.read(rejected.body());
        assertEquals("OCR_UNREADABLE_TEXT", failed.payload().path("error").path("code").asText());
        assertEquals(2, failed.payload().path("source_revision").asInt());
        assertEquals("rejected", failed.payload().path("metadata").path("input_processing").path("status").asText());
        assertEquals(1, json(get("/translations?session_id=s&after=1")).path("events").size());
    }
    @Test void conflictingIdsRejectedWithoutChangingExistingTranslation() throws Exception {
        post(chat("one", "s", "I am going to eat dinner."));
        var result = post(chat("one", "s", "Hello!"));
        assertEquals(409, result.statusCode());
        assertEquals("conflicting_event_id", json(result).path("error").path("code").asText());
        assertEquals(1, json(get("/translations?session_id=s&after=0")).path("cursor").asInt());
    }
    @Test void sessionsAreIsolatedAndFeedContainsOnlyTranslations() throws Exception {
        post(chat("one", "s", "Hello!"));
        post(chat("one", "other", "I am going to eat dinner."));
        assertEquals(1, json(get("/translations?session_id=other&after=0")).path("events").size());
        assertEquals(0, json(get("/translations?session_id=unseen&after=0")).path("events").size());
        assertEquals(409, get("/translations?session_id=unseen&after=1").statusCode());
    }
    @Test void feedRetentionRestartAndCursorRecoveryAreExplicit() throws Exception {
        for (int i = 1; i <= 4; i++) post(chat("e" + i, "s", "Hello!"));
        var retained = json(get("/translations?session_id=s&after=0"));
        assertEquals(2, retained.path("events").size()); assertEquals(4, retained.path("cursor").asInt());
        var expired = get("/translations?session_id=s&after=1");
        assertEquals(409, expired.statusCode()); assertEquals(0, json(expired).path("reset_cursor").asInt());
        assertEquals(200, get("/translations?session_id=s&after=2").statusCode());
        assertEquals(409, get("/translations?session_id=s&after=999").statusCode());
        var restart = get("/translations?session_id=s&after=0&instance_id=old");
        assertEquals("instance_changed", json(restart).path("error").path("code").asText());
    }
    @Test void malformedEncodingAndJsonAreRejected() throws Exception {
        for (byte[] raw : List.of("{}".getBytes(StandardCharsets.UTF_8), new byte[]{(byte) 0xff},
                ("\uFEFF" + codec.write(chat("x", "s", "Hello!"))).getBytes(StandardCharsets.UTF_8),
                (codec.write(chat("x", "s", "Hello!")) + "{}").getBytes(StandardCharsets.UTF_8)))
            assertEquals(400, post(raw, "application/json").statusCode());
        assertEquals(415, post("{}".getBytes(StandardCharsets.UTF_8), "text/plain").statusCode());
        assertEquals(413, post(new byte[1_048_577], "application/json").statusCode());
    }
    @Test void completeNearLimitUploadsConsistentlyReturnTheFull413Body() throws Exception {
        for (int attempt = 0; attempt < 8; attempt++) {
            var response = post(new byte[1_048_577], "application/json");
            assertEquals(413, response.statusCode());
            assertEquals("invalid_body_size", json(response).path("error").path("code").asText());
        }
        assertEquals(0, repository.version("s"));
        assertTrue(repository.snapshot("s", null, 32, 12000).messages().isEmpty());
    }
    @Test void enormousDeclaredLengthWithoutBodyIsRejectedWithoutWaitingForUpload() throws Exception {
        try (Socket socket = unfinishedUpload(100_000_000, new byte[0])) {
            long started = System.nanoTime();
            assertOversizedResponse(socket);
            assertTrue(Duration.ofNanos(System.nanoTime() - started).toMillis() < 1000,
                    "Very large Content-Length must not trigger an upload-sized drain");
            assertRejectedConnectionCloses(socket);
        }
        assertEquals(0, repository.version("s"));
        assertEquals(200, get("/health").statusCode());
    }
    @Test void incompleteNearLimitUploadsMeetTheDeadlineAndDoNotExhaustWorkers() throws Exception {
        // Keep more than the eight handler slots open: a server that blocks forever while
        // closing unread input would exhaust its workers instead of completing this loop.
        var sockets = new ArrayList<Socket>();
        try {
            for (int attempt = 0; attempt < 10; attempt++) {
                Socket socket = unfinishedUpload(1_048_577, "{".getBytes(StandardCharsets.UTF_8));
                sockets.add(socket);
                long started = System.nanoTime();
                assertOversizedResponse(socket);
                assertTrue(Duration.ofNanos(System.nanoTime() - started).toMillis() < 1500,
                        "Incomplete body must be rejected after the bounded discard deadline");
                assertRejectedConnectionCloses(socket);
            }
            assertEquals(200, get("/health").statusCode());
            assertEquals(0, repository.version("s"));
            assertTrue(repository.snapshot("s", null, 32, 12000).messages().isEmpty());
        } finally {
            for (Socket socket : sockets) socket.close();
        }
    }
    private Socket unfinishedUpload(long declaredLength, byte[] initialBody) throws Exception {
        Socket socket = new Socket("127.0.0.1", server.port());
        socket.setSoTimeout(2000);
        String headers = "POST /events HTTP/1.1\r\nHost: 127.0.0.1:" + server.port()
                + "\r\nContent-Type: application/json\r\nContent-Length: " + declaredLength + "\r\n\r\n";
        socket.getOutputStream().write(headers.getBytes(StandardCharsets.US_ASCII));
        socket.getOutputStream().write(initialBody);
        socket.getOutputStream().flush();
        return socket; // Deliberately do not half-close; the server must enforce its own deadline.
    }
    private void assertOversizedResponse(Socket socket) throws Exception {
        var input = socket.getInputStream();
        var header = new ByteArrayOutputStream();
        int terminator = 0;
        while (terminator != 0x0d0a0d0a) {
            int next = input.read();
            assertTrue(next >= 0, "Connection closed before rejection headers");
            header.write(next);
            assertTrue(header.size() <= 8192, "Unexpectedly long response headers");
            terminator = (terminator << 8) | next;
        }
        String headers = header.toString(StandardCharsets.US_ASCII);
        assertTrue(headers.startsWith("HTTP/1.1 413 "), headers);
        int length = headers.lines().filter(line -> line.toLowerCase(Locale.ROOT).startsWith("content-length:"))
                .mapToInt(line -> Integer.parseInt(line.substring(line.indexOf(':') + 1).strip())).findFirst().orElseThrow();
        assertTrue(length > 0 && length <= 1024);
        byte[] body = input.readNBytes(length);
        assertEquals(length, body.length, "Rejection body must not be reset midway");
        assertEquals("invalid_body_size", codec.mapper().readTree(body).path("error").path("code").asText());
    }
    private void assertRejectedConnectionCloses(Socket socket) throws Exception {
        long started = System.nanoTime();
        try { assertEquals(-1, socket.getInputStream().read()); }
        catch (SocketException closed) { /* Reset after the full rejection body also terminates the upload. */ }
        assertTrue(Duration.ofNanos(System.nanoTime() - started).toMillis() < 1000,
                "Cleanup must not remain blocked on unread input");
    }
    @Test void outputEventsCannotBeSubmittedAsInputsAndBrowserOriginIsRejected() throws Exception {
        var translated = post(chat("x", "s", "Hello!"));
        assertEquals(400, post(translated.body().getBytes(StandardCharsets.UTF_8), "application/json").statusCode());
        var request = HttpRequest.newBuilder(URI.create(base + "/health")).header("Origin", "http://example.test").GET().build();
        assertEquals(403, client.send(request, HttpResponse.BodyHandlers.ofString()).statusCode());
        assertEquals(405, get("/events").statusCode());
    }
    @Test void queryValidationDoesNotLeakOtherSessions() throws Exception {
        for (String query : List.of("", "session_id=s&after=-1", "session_id=s&after=bad", "session_id=s&session_id=t", "session_id=s&unknown=1"))
            assertEquals(400, get("/translations?" + query).statusCode());
    }
    @Test void slowModelDoesNotBlockHealthOrTranslationPolling() throws Exception {
        server.close(); client.close();
        CountDownLatch entered = new CountDownLatch(1), release = new CountDownLatch(1);
        start((text, language) -> {
            entered.countDown();
            try { if (!release.await(3, TimeUnit.SECONDS)) throw new IllegalStateException(); }
            catch (InterruptedException e) { Thread.currentThread().interrupt(); throw new IllegalStateException(); }
            return new TranslationModel.Translation("你好！", "en");
        });
        var request = HttpRequest.newBuilder(URI.create(base + "/events")).header("Content-Type", "application/json")
                .POST(HttpRequest.BodyPublishers.ofString(codec.write(chat("one", "s", "Hello!")))).build();
        var pending = client.sendAsync(request, HttpResponse.BodyHandlers.ofString());
        try {
            assertTrue(entered.await(2, TimeUnit.SECONDS));
            assertEquals(200, get("/health").statusCode());
            assertEquals(0, json(get("/translations?session_id=s&after=0")).path("events").size());
        } finally { release.countDown(); }
        assertEquals(200, pending.get(3, TimeUnit.SECONDS).statusCode());
    }
}
