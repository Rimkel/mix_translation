package com.mixtranslation.agent.transport;

import com.mixtranslation.agent.core.Workflow;
import com.mixtranslation.agent.protocol.Events.Event;
import com.mixtranslation.agent.protocol.ProtocolCodec;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.locks.ReentrantLock;
import java.util.function.BiConsumer;
import java.util.function.Supplier;

/** Short ordered admission, independent provider lanes, per-session ordered publication. */
final class TranslationScheduler implements AutoCloseable {
    static final int MAX_BATCH = 3;
    private static final int CACHE_SIZE = 2048;
    // The HTTP service has eight handlers. Keep two free for polling and acknowledgements.
    private static final int CHAT_REQUESTS = 4;
    private static final int DRAFT_REQUESTS = 2;
    static final class Busy extends RuntimeException {}
    private record Key(String session, String event) {
        Key(Event input) { this(input.sessionId(), input.eventId()); }
    }

    private static final class Slot {
        final Event input;
        final CompletableFuture<String> response = new CompletableFuture<>();
        boolean finished;
        String json; // null is an acknowledged no-output event
        Throwable error;
        Slot(Event input) { this.input = input; }
    }

    private final ReentrantLock lock = new ReentrantLock(true);
    private final Map<Key, Slot> inFlight = new HashMap<>();
    private final LinkedHashMap<Key, Slot> completed = new LinkedHashMap<>();
    private final Map<String, Deque<Slot>> ordered = new HashMap<>();
    private final Semaphore chatRequests = new Semaphore(CHAT_REQUESTS);
    private final Semaphore draftRequests = new Semaphore(DRAFT_REQUESTS);
    private final ThreadPoolExecutor chats;
    private final ThreadPoolExecutor drafts;
    private final Workflow workflow;
    private final ProtocolCodec codec;
    private final BiConsumer<String, String> publish;
    private boolean closed;

    TranslationScheduler(Workflow workflow, ProtocolCodec codec, BiConsumer<String, String> publish,
                         int chatParallelism) {
        if (chatParallelism < 1 || chatParallelism > MAX_BATCH)
            throw new IllegalArgumentException("Chat parallelism must be 1..3");
        this.workflow = workflow;
        this.codec = codec;
        this.publish = publish;
        chats = pool("chat", chatParallelism, CHAT_REQUESTS * MAX_BATCH);
        drafts = pool("draft", DRAFT_REQUESTS, DRAFT_REQUESTS);
    }

    private static ThreadPoolExecutor pool(String lane, int workers, int capacity) {
        return new ThreadPoolExecutor(workers, workers, 0, TimeUnit.SECONDS, new ArrayBlockingQueue<>(capacity),
                Thread.ofPlatform().daemon().name("translation-" + lane + "-", 0).factory());
    }

    /** Wait only in HTTP handlers, never in the admission section or a model worker. */
    List<String> execute(List<Event> inputs) throws InterruptedException, ExecutionException {
        if (inputs.isEmpty() || inputs.size() > MAX_BATCH || inputs.size() > 1
                && inputs.stream().anyMatch(event -> !"chat.observed".equals(event.type())
                || !event.sessionId().equals(inputs.getFirst().sessionId())))
            throw new IllegalArgumentException("Expected one event or a single session's observations");
        var permits = switch (inputs.getFirst().type()) {
            case "chat.observed" -> chatRequests;
            case "draft.requested" -> draftRequests;
            case "draft.result" -> null;
            default -> throw new IllegalArgumentException("Unknown event");
        };
        boolean acquired = permits != null && permits.tryAcquire();
        try {
            var slots = admit(inputs, permits == null || acquired);
            List<String> result = new ArrayList<>(inputs.size());
            for (var slot : slots) result.add(slot.response.get());
            return result;
        } finally {
            if (acquired) permits.release();
        }
    }

    private List<Slot> admit(List<Event> inputs, boolean canWait) {
        lock.lock();
        try {
            if (closed) throw new Busy();
            List<Slot> slots = new ArrayList<>(inputs.size());
            Map<Key, Slot> fresh = new LinkedHashMap<>();
            for (var event : inputs) {
                Key key = new Key(event);
                Slot slot = completed.get(key);
                if (slot == null) slot = inFlight.get(key);
                if (slot == null) slot = fresh.computeIfAbsent(key, ignored -> new Slot(event));
                if (!slot.input.equals(event)) throw new Workflow.Conflict();
                slots.add(slot);
            }
            // Fully cached responses cost no worker or waiting HTTP slot.
            if (!canWait && slots.stream().anyMatch(slot -> !slot.response.isDone())) throw new Busy();
            if (fresh.isEmpty()) return slots;
            String lane = inputs.getFirst().type();
            boolean chat = lane.equals("chat.observed");
            // HTTP waiters can be interrupted before their workers exit. Bound the
            // jobs separately, including completed-but-not-published observations.
            long outstanding = inFlight.values().stream().filter(slot -> slot.input.type().equals(lane)).count();
            if (outstanding + fresh.size() > (chat ? CHAT_REQUESTS * MAX_BATCH : DRAFT_REQUESTS)) throw new Busy();
            var work = workflow.prepare(fresh.values().stream().map(slot -> slot.input).toList()).iterator();
            for (var entry : fresh.entrySet()) {
                Slot slot = entry.getValue();
                inFlight.put(entry.getKey(), slot);
                if (chat) ordered.computeIfAbsent(slot.input.sessionId(), ignored -> new ArrayDeque<>()).addLast(slot);
                var operation = work.next();
                switch (slot.input.type()) {
                    case "chat.observed" -> chats.execute(() -> run(slot, operation));
                    case "draft.requested" -> drafts.execute(() -> run(slot, operation));
                    case "draft.result" -> commit(slot); // already stored during admission
                    default -> throw new IllegalStateException("Unknown lane");
                }
            }
            return slots;
        } finally { lock.unlock(); }
    }

    private void run(Slot slot, Supplier<Optional<Event>> operation) {
        String output = null;
        Throwable failure = null;
        try { output = operation.get().map(codec::write).orElse(null); }
        catch (Throwable unexpected) { failure = unexpected; }
        finally { finish(slot, output, failure); }
        if (failure instanceof Error error) throw error;
    }

    private void finish(Slot slot, String output, Throwable failure) {
        lock.lock();
        try {
            if (closed) return;
            slot.json = output;
            slot.error = failure;
            slot.finished = true;
            if (!slot.input.type().equals("chat.observed")) {
                commit(slot);
                return;
            }
            String session = slot.input.sessionId();
            Deque<Slot> queue = ordered.get(session);
            while (!queue.isEmpty() && queue.getFirst().finished) commit(queue.removeFirst());
            if (queue.isEmpty()) ordered.remove(session);
        } finally { lock.unlock(); }
    }

    private void commit(Slot slot) {
        Key key = new Key(slot.input);
        inFlight.remove(key);
        completed.put(key, slot);
        if (completed.size() > CACHE_SIZE) completed.pollFirstEntry();
        if (slot.error == null && slot.json != null && slot.input.type().equals("chat.observed")) {
            try {
                publish.accept(slot.input.sessionId(), slot.json);
            } catch (RuntimeException failure) {
                // A failed publication must never leave this or later waiters stranded.
                slot.error = failure;
            }
        }
        if (slot.error == null) slot.response.complete(slot.json);
        else slot.response.completeExceptionally(slot.error);
    }

    @Override public void close() {
        lock.lock();
        try {
            closed = true;
            inFlight.values().forEach(slot -> slot.response.cancel(false));
            inFlight.clear();
            completed.clear();
            ordered.clear();
            chats.shutdownNow();
            drafts.shutdownNow();
        } finally { lock.unlock(); }
    }
}
