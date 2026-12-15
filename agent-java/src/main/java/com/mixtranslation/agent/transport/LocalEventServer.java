package com.mixtranslation.agent.transport;

import com.mixtranslation.agent.core.Workflow;
import com.mixtranslation.agent.protocol.Events.Event;
import com.mixtranslation.agent.protocol.ProtocolCodec;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.net.URLDecoder;
import java.nio.ByteBuffer;
import java.nio.charset.CodingErrorAction;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicBoolean;

/** Loopback transport only. Business decisions remain in the single Workflow. */
public final class LocalEventServer implements AutoCloseable {
    private static final int MAX_BODY = 1_048_576;
    private static final int MAX_REJECT_DISCARD = MAX_BODY + 65_536;
    private static final int REJECT_DISCARD_MILLIS = 500;
    private static final int REJECT_CLOSE_MILLIS = 250;
    private static final int MAX_FEED_BYTES = 524_288;
    private static final int MAX_SESSIONS = 128;
    private final HttpServer server;
    private final ExecutorService executor;
    private final ProtocolCodec codec;
    private final TranslationScheduler scheduler;
    private final String instanceId = UUID.randomUUID().toString();
    private final LinkedHashMap<String, Feed> feeds = new LinkedHashMap<>();
    private final int retainedEvents;
    private final CountDownLatch closed = new CountDownLatch(1);
    private final AtomicBoolean closing = new AtomicBoolean();
    private record Item(long cursor, String json, int bytes) {}
    private static final class Feed {
        long cursor;
        final Deque<Item> items = new ArrayDeque<>();
    }
    private static final class Rejected extends RuntimeException {
        final int status;
        final String code;
        final FutureTask<Void> discard;
        Rejected(int status, String code) { this(status, code, null); }
        Rejected(int status, String code, FutureTask<Void> discard) {
            this.status = status; this.code = code; this.discard = discard;
        }
    }

    public LocalEventServer(int port, ProtocolCodec codec, Workflow workflow) throws IOException {
        this(port, codec, workflow, 512);
    }
    LocalEventServer(int port, ProtocolCodec codec, Workflow workflow, int retainedEvents) throws IOException {
        this(port, codec, workflow, retainedEvents, TranslationScheduler.MAX_BATCH);
    }
    public LocalEventServer(int port, ProtocolCodec codec, Workflow workflow,
                            int retainedEvents, int chatParallelism) throws IOException {
        if (port < 0 || port > 65535 || retainedEvents < 1 || retainedEvents > 512)
            throw new IllegalArgumentException("Invalid local service configuration");
        this.codec = codec;
        this.retainedEvents = retainedEvents;
        scheduler = new TranslationScheduler(workflow, codec, this::appendTranslation, chatParallelism);
        server = HttpServer.create(new InetSocketAddress("127.0.0.1", port), 32);
        executor = new ThreadPoolExecutor(8, 8, 0, TimeUnit.SECONDS,
                new ArrayBlockingQueue<>(64), new ThreadPoolExecutor.AbortPolicy());
        server.setExecutor(executor);
        server.createContext("/", this::handle);
    }
    public int port() { return server.getAddress().getPort(); }
    public String instanceId() { return instanceId; }
    public void start() { server.start(); }
    public void awaitClose() throws InterruptedException { closed.await(); }

    private void handle(HttpExchange exchange) throws IOException {
        boolean rejected = false;
        try {
            try {
                // Browsers and remote callers are not part of this local process protocol.
                if (exchange.getRequestHeaders().containsKey("Origin")) throw new Rejected(403, "origin_not_allowed");
                String host = exchange.getRequestHeaders().getFirst("Host");
                if (host == null || !(host.equals("127.0.0.1:" + port()) || host.equals("localhost:" + port())))
                    throw new Rejected(403, "host_not_allowed");
                String path = exchange.getRequestURI().getPath();
                switch (path) {
                    case "/health" -> {
                        requireMethod(exchange, "GET");
                        replyJson(exchange, 200, Map.of("status", "ok", "schema_version", "1.0", "instance_id", instanceId));
                    }
                    case "/events", "/events/batch" -> {
                        requireMethod(exchange, "POST");
                        event(exchange, path.equals("/events/batch"));
                    }
                    case "/translations" -> { requireMethod(exchange, "GET"); translations(exchange); }
                    default -> throw new Rejected(404, "unknown_route");
                }
            } catch (Rejected e) {
                rejected = true;
                Map<String, Object> error = new LinkedHashMap<>();
                error.put("error", Map.of("code", e.code, "message", "无法完成本机翻译请求。"));
                if (e.status == 409 && (e.code.equals("cursor_expired") || e.code.equals("instance_changed"))) {
                    error.put("instance_id", instanceId);
                    error.put("reset_cursor", 0);
                }
                try { replyJson(exchange, e.status, error); }
                finally {
                    // Interrupting a blocked SocketChannel read closes the connection. First send
                    // the rejection, so a stalled uploader can still receive the complete error.
                    if (e.discard != null) e.discard.cancel(true);
                }
            } catch (IllegalArgumentException e) {
                replyJson(exchange, 400, Map.of("error", Map.of("code", "invalid_event", "message", "事件或请求格式错误。")));
            } catch (Exception e) {
                // Never include SDK errors, request text, headers or credentials.
                replyJson(exchange, 500, Map.of("error", Map.of("code", "service_error", "message", "本机翻译服务异常。")));
            }
        } finally {
            if (rejected) closeRejected(exchange);
            else exchange.close();
        }
    }
    private static void requireMethod(HttpExchange exchange, String method) {
        if (!exchange.getRequestMethod().equals(method)) throw new Rejected(405, "method_not_allowed");
    }
    private void event(HttpExchange exchange, boolean batch) throws IOException, InterruptedException, ExecutionException {
        if (exchange.getRequestURI().getRawQuery() != null) throw new Rejected(400, "unexpected_query");
        String media = exchange.getRequestHeaders().getFirst("Content-Type");
        if (media == null || !media.toLowerCase(Locale.ROOT).matches("application/json(?:\\s*;\\s*charset=utf-8)?"))
            throw new Rejected(415, "json_required");
        if (exchange.getRequestHeaders().containsKey("Content-Encoding") || exchange.getRequestHeaders().containsKey("Transfer-Encoding"))
            throw new Rejected(400, "unsupported_encoding");
        var lengths = exchange.getRequestHeaders().get("Content-Length");
        if (lengths == null || lengths.size() != 1) throw new Rejected(411, "content_length_required");
        long length;
        try { length = Long.parseLong(lengths.getFirst()); }
        catch (NumberFormatException e) { throw new Rejected(400, "invalid_body_size"); }
        if (length <= 0) throw new Rejected(400, "invalid_body_size");
        if (length > MAX_BODY) throw new Rejected(413, "invalid_body_size", discardOversized(exchange, length));
        byte[] raw = exchange.getRequestBody().readNBytes((int) length + 1);
        if (raw.length != length) throw new Rejected(400, "incomplete_body");
        String json;
        try {
            json = StandardCharsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPORT)
                    .onUnmappableCharacter(CodingErrorAction.REPORT).decode(ByteBuffer.wrap(raw)).toString();
        } catch (java.nio.charset.CharacterCodingException e) { throw new Rejected(400, "invalid_utf8"); }
        if (json.startsWith("\uFEFF")) throw new Rejected(400, "bom_not_allowed");
        List<Event> inputs;
        if (batch) {
            inputs = observations(json);
        } else {
            Event input = codec.read(json);
            if (!Set.of("chat.observed", "draft.requested", "draft.result").contains(input.type()))
                throw new Rejected(400, "input_event_required");
            inputs = List.of(input);
        }
        String session = inputs.getFirst().sessionId();
        if (session.startsWith(Workflow.QUICK_PREFIX) && !session.equals(Workflow.QUICK_PREFIX + instanceId))
            throw new Rejected(409, "instance_changed");
        List<String> results;
        try { results = scheduler.execute(inputs); }
        catch (Workflow.Conflict e) { throw new Rejected(409, "conflicting_event_id"); }
        catch (TranslationScheduler.Busy e) { throw new Rejected(503, "scheduler_busy"); }
        if (batch) {
            // Items are already schema-validated JSON, null represents a single-event 204.
            String body = "{\"results\":[" + String.join(",", results) + "]}\n";
            reply(exchange, 200, body.getBytes(StandardCharsets.UTF_8));
        } else {
            String response = results.getFirst();
            if (response == null) reply(exchange, 204, new byte[0]);
            else reply(exchange, 200, (response + "\n").getBytes(StandardCharsets.UTF_8));
        }
    }

    private List<Event> observations(String json) {
        com.fasterxml.jackson.databind.JsonNode body;
        try { body = codec.mapper().readTree(json); }
        catch (IOException e) { throw new Rejected(400, "invalid_batch"); }
        var events = body.path("events");
        if (!body.isObject() || body.size() != 1 || !events.isArray()
                || events.isEmpty() || events.size() > TranslationScheduler.MAX_BATCH)
            throw new Rejected(400, "invalid_batch");
        List<Event> inputs = new ArrayList<>(events.size());
        for (var node : events) {
            Event input = codec.readEvent(node);
            if (!"chat.observed".equals(input.type())
                    || !inputs.isEmpty() && !inputs.getFirst().sessionId().equals(input.sessionId()))
                throw new Rejected(400, "invalid_batch");
            inputs.add(input);
        }
        return inputs;
    }

    private static FutureTask<Void> discardOversized(HttpExchange exchange, long length) {
        // A near-limit upload can finish without allocating its body or leaving unread socket
        // data that resets the response on Windows. Arbitrarily large declarations are rejected
        // immediately. available() is unsuitable: the JDK server stream does not query the socket.
        if (length > MAX_REJECT_DISCARD) return null;
        FutureTask<Void> discard = new FutureTask<>(() -> {
            byte[] buffer = new byte[8192];
            var input = exchange.getRequestBody();
            long remaining = length;
            while (remaining > 0) {
                int count = input.read(buffer, 0, (int) Math.min(buffer.length, remaining));
                if (count < 0) break;
                remaining -= count;
            }
            return null;
        });
        Thread.ofVirtual().name("local-event-reject-discard").start(discard);
        try { discard.get(REJECT_DISCARD_MILLIS, TimeUnit.MILLISECONDS); }
        catch (TimeoutException | ExecutionException ignored) { /* Still reject; cancel after replying. */ }
        catch (InterruptedException interrupted) { Thread.currentThread().interrupt(); }
        return discard;
    }

    private static void closeRejected(HttpExchange exchange) {
        // HttpExchange.close itself drains unread input, which may otherwise wait forever on
        // a client that sent only headers. Keep this cleanup off the handler's blocking read.
        FutureTask<Void> close = new FutureTask<>(() -> { exchange.close(); return null; });
        Thread.ofVirtual().name("local-event-reject-close").start(close);
        try { close.get(REJECT_CLOSE_MILLIS, TimeUnit.MILLISECONDS); }
        catch (TimeoutException | ExecutionException ignored) { close.cancel(true); }
        catch (InterruptedException interrupted) {
            close.cancel(true);
            Thread.currentThread().interrupt();
        }
    }
    private synchronized void appendTranslation(String session, String json) {
        Feed feed = feeds.computeIfAbsent(session, ignored -> new Feed());
        feed.items.addLast(new Item(++feed.cursor, json, json.getBytes(StandardCharsets.UTF_8).length));
        while (feed.items.size() > retainedEvents) feed.items.removeFirst();
        if (feeds.size() > MAX_SESSIONS) feeds.remove(feeds.keySet().iterator().next());
    }
    private void translations(HttpExchange exchange) throws IOException {
        Map<String, String> query = query(exchange.getRequestURI().getRawQuery());
        if (!Set.of("session_id", "after", "instance_id").containsAll(query.keySet())) throw new Rejected(400, "invalid_query");
        String session = query.get("session_id");
        if (session == null || session.isBlank() || session.length() > 256) throw new Rejected(400, "session_required");
        long after;
        try { after = Long.parseLong(query.getOrDefault("after", "0")); }
        catch (NumberFormatException e) { throw new Rejected(400, "invalid_cursor"); }
        if (after < 0) throw new Rejected(400, "invalid_cursor");
        if (query.containsKey("instance_id") && !instanceId.equals(query.get("instance_id"))) throw new Rejected(409, "instance_changed");
        List<com.fasterxml.jackson.databind.JsonNode> events = new ArrayList<>();
        long cursor = after;
        synchronized (this) {
            Feed feed = feeds.get(session);
            if (feed == null) {
                if (after != 0) throw new Rejected(409, "cursor_expired");
            } else {
                if (after > feed.cursor || (after != 0 && after < feed.items.getFirst().cursor() - 1))
                    throw new Rejected(409, "cursor_expired");
                int bytes = 0;
                for (Item item : feed.items) {
                    if (item.cursor() <= after) continue;
                    if (!events.isEmpty() && bytes + item.bytes() > MAX_FEED_BYTES) break;
                    events.add(codec.mapper().readTree(item.json()));
                    bytes += item.bytes();
                    cursor = item.cursor();
                }
            }
        }
        replyJson(exchange, 200, Map.of("events", events, "cursor", cursor, "instance_id", instanceId));
    }
    private static Map<String, String> query(String raw) {
        Map<String, String> values = new HashMap<>();
        if (raw == null || raw.isEmpty() || raw.length() > 4096) throw new Rejected(400, "invalid_query");
        for (String pair : raw.split("&")) {
            String[] parts = pair.split("=", 2);
            if (parts.length != 2) throw new Rejected(400, "invalid_query");
            String key = URLDecoder.decode(parts[0], StandardCharsets.UTF_8);
            if (values.putIfAbsent(key, URLDecoder.decode(parts[1], StandardCharsets.UTF_8)) != null)
                throw new Rejected(400, "invalid_query");
        }
        return values;
    }
    private void replyJson(HttpExchange exchange, int status, Object value) throws IOException {
        reply(exchange, status, codec.mapper().writeValueAsBytes(value));
    }
    private static void reply(HttpExchange exchange, int status, byte[] body) throws IOException {
        exchange.getResponseHeaders().set("Content-Type", "application/json; charset=utf-8");
        exchange.getResponseHeaders().set("Cache-Control", "no-store");
        exchange.getResponseHeaders().set("Connection", "close");
        exchange.sendResponseHeaders(status, status == 204 ? -1 : body.length);
        if (status != 204) exchange.getResponseBody().write(body);
    }
    @Override public void close() {
        if (closing.compareAndSet(false, true)) {
            server.stop(0);
            scheduler.close();
            executor.shutdownNow();
            closed.countDown();
        }
    }
}
