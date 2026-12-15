package com.mixtranslation.agent.core;

import com.mixtranslation.agent.protocol.Events.*;
import com.mixtranslation.agent.input.OcrInputProcessor.PreparedInput;
import com.mixtranslation.agent.input.OcrSpeaker;
import com.mixtranslation.agent.input.OcrInputProcessor;
import java.util.*;
import java.util.concurrent.TimeUnit;
import java.util.function.LongSupplier;
import java.util.function.Supplier;

/**
 * Process-local, ordered facts. Hold this repository's monitor across multi-step
 * admission, never across model calls. A snapshot contains immutable message
 * values, so a later completion cannot alter the inputs of a running draft.
 */
public final class SessionRepository {
    public record Message(ChatObserved observed, String language, PreparedInput prepared, String authorHint) {
        public Message(ChatObserved observed, String language, PreparedInput prepared) {
            this(observed, language, prepared, observed.authorHint());
        }
        public Message(ChatObserved observed, String language) {
            this(observed, language, PreparedInput.unchanged(observed.rawText()));
        }
    }
    public record Snapshot(long version, List<Message> messages) {
        public Snapshot { messages = List.copyOf(messages); }
    }
    /** One entry per accepted revision. Only the reference to its value changes. */
    private static final class Fact {
        final Event event;
        Message message;
        boolean languageCompleted;
        boolean own;

        Fact(Event event, ChatObserved observed) {
            this.event = event;
            this.message = new Message(observed, "und");
        }

        void setLanguage(String language) {
            message = new Message(message.observed(), language, message.prepared(), message.authorHint());
            languageCompleted = true;
        }
    }

    private record Preview(String digest, long created) {}
    private record Key(String sessionId, String eventId) {
        Key(Event event) { this(event.sessionId(), event.eventId()); }
    }
    private record Anchor(Event event, long version) {}
    private record Pending(Event event, Fact fact) {}
    static final int MAX_SESSIONS = 32;
    static final int MAX_SEEN = 4096;
    static final int MAX_RESULTS = 256;
    static final int WINDOW = 512;
    static final int MAX_ANCHORS = 1024;
    private static final int MAX_PREVIEWS = 16;
    private static final long PREVIEW_TTL = TimeUnit.MINUTES.toNanos(2);
    private static final class Session {
        long version;
        // Both the oldest valid cutoff and the preceding window it could see
        // must fit. Re-reading a retained cutoff never silently shortens it.
        final Fact[] history = new Fact[2 * WINDOW];
        final Map<String, Fact> current = new HashMap<>();
        final LinkedHashMap<String, Anchor> anchors = new LinkedHashMap<>();
        final Map<String, Pending> pending = new HashMap<>();
        final Deque<DraftResult> results = new ArrayDeque<>();
        final Deque<Preview> previews = new ArrayDeque<>();

        Fact at(long revision) {
            return history[(int) (revision % history.length)];
        }

        void append(Fact fact) {
            version++;
            if (version > WINDOW) {
                Fact old = at(version - WINDOW);
                // A newer revision of this message may still be current.
                current.remove(old.message.observed().messageId(), old);
            }
            history[(int) (version % history.length)] = fact;
            current.put(fact.message.observed().messageId(), fact);
        }

        void anchor(Event event) {
            anchors.put(event.eventId(), new Anchor(event, version));
            while (anchors.size() > MAX_ANCHORS || anchors.firstEntry().getValue().version() <= version - WINDOW)
                anchors.pollFirstEntry();
        }

        void prune(long now) {
            while (!previews.isEmpty() && now - previews.getFirst().created() >= PREVIEW_TTL)
                previews.removeFirst();
        }
    }
    private final LinkedHashMap<String, Session> sessions = new LinkedHashMap<>(16, .75f, true);
    private final LinkedHashMap<Key, Event> seen = new LinkedHashMap<>();
    private final Set<String> ownAuthors;
    private final LongSupplier nanos;

    public SessionRepository() { this("我"); }
    public SessionRepository(String ownAuthors) { this(ownAuthors, System::nanoTime); }
    SessionRepository(String ownAuthors, LongSupplier nanos) {
        this.ownAuthors = Set.copyOf(Arrays.stream(ownAuthors.split(","))
                .map(OcrInputProcessor::comparisonText).filter(name -> !name.isEmpty()).toList());
        this.nanos = nanos;
    }

    // A proposal is not a sent message. Only an OCR observation with a self
    // marker can use this short-lived, session-local corroborating evidence.
    void preview(String sessionId, String translation) {
        String digest = echoDigest(translation);
        synchronized (this) {
            var state = session(sessionId);
            long now = nanos.getAsLong();
            state.prune(now);
            if (state.previews.size() == MAX_PREVIEWS) state.previews.removeFirst();
            state.previews.addLast(new Preview(digest, now));
        }
    }
    private static String echoDigest(String text) {
        return Workflow.sha256(OcrInputProcessor.comparisonText(text));
    }

    private Session session(String id) {
        var existing = sessions.get(id);
        if (existing != null) return existing;
        if (sessions.size() == MAX_SESSIONS) {
            // HTTP admission allows at most 12 observations and 2 drafts at once.
            var evict = sessions.entrySet().stream().filter(entry -> entry.getValue().pending.isEmpty())
                    .findFirst().orElseThrow(() -> new IllegalStateException("All sessions in use"));
            sessions.remove(evict.getKey());
        }
        var state = new Session();
        sessions.put(id, state);
        return state;
    }

    /** Called under the admission lock. A delayed worker owns the original fact
     * even if its slot in the history ring is reused before the model returns. */
    synchronized <T> Supplier<T> retain(Event event, Supplier<T> task) {
        var state = session(event.sessionId());
        Fact fact = "chat.observed".equals(event.type()) ? state.at(state.version) : null;
        state.pending.put(event.eventId(), new Pending(event, fact));
        return () -> {
            try { return task.get(); }
            finally {
                synchronized (SessionRepository.this) { state.pending.remove(event.eventId()); }
            }
        };
    }

    /** Validate an entire batch under the admission lock before registering any event. */
    synchronized boolean checkConflict(Event event) {
        var state = sessions.get(event.sessionId());
        Event previous = seen.get(new Key(event));
        if (previous == null && state != null) {
            var pending = state.pending.get(event.eventId());
            var anchor = state.anchors.get(event.eventId());
            if (pending != null) previous = pending.event();
            else if (anchor != null) previous = anchor.event();
        }
        if (previous != null && !previous.equals(event)) throw new IllegalArgumentException("Conflicting event_id");
        return previous != null;
    }

    public synchronized boolean first(Event event) {
        if (checkConflict(event)) return false;
        seen.put(new Key(event), event);
        if (seen.size() > MAX_SEEN) seen.pollFirstEntry();
        return true;
    }
    public synchronized boolean observe(Event event, ChatObserved observed) {
        var state = session(event.sessionId());
        if (state.anchors.containsKey(event.eventId())) return false;
        var previous = state.current.get(observed.messageId());
        if (previous != null && previous.message.observed().revision() >= observed.revision()) {
            state.anchor(event);
            return false;
        }
        state.append(new Fact(event, observed));
        state.anchor(event);
        return true;
    }
    public synchronized void language(Event event, ChatObserved observed, String language) {
        currentObservation(session(event.sessionId()), event, observed).setLanguage(language);
    }

    /** A model may only complete its own admitted revision, even after a correction. */
    synchronized void completeLanguage(Event event, ChatObserved observed, String language) {
        var state = session(event.sessionId());
        var pending = state.pending.get(event.eventId());
        var anchor = state.anchors.get(event.eventId());
        if (pending == null && anchor == null) throw new IllegalArgumentException("Unknown observation event");
        Fact fact = pending == null ? state.at(anchor.version()) : pending.fact();
        // Stale aliases have a valid cutoff but did not produce the fact.
        if (fact == null || !fact.event.equals(event) || !fact.message.observed().equals(observed))
            throw new IllegalArgumentException("Language completion must match the admitted observation");
        if (fact.languageCompleted) {
            if (!Objects.equals(fact.message.language(), language))
                throw new IllegalArgumentException("Conflicting language completion");
            return;
        }
        fact.setLanguage(language);
    }

    /** Returns true only for locally marked OCR rows which require no translation. */
    public synchronized boolean prepared(Event event, ChatObserved observed, PreparedInput prepared) {
        var state = session(event.sessionId());
        var fact = currentObservation(state, event, observed);
        var speaker = prepared.usable() ? OcrSpeaker.read(observed, prepared.text())
                : new OcrSpeaker(observed.authorHint(), prepared.text());
        fact.message = new Message(observed, fact.message.language(), prepared, speaker.name());
        if (!prepared.usable() || !"ocr".equals(observed.source()) || speaker.name() == null) return false;
        fact.own = ownAuthors.contains(OcrInputProcessor.comparisonText(speaker.name()));
        if (!fact.own && speaker.requiresEchoMatch()) {
            state.prune(nanos.getAsLong());
            String digest = echoDigest(speaker.body());
            fact.own = state.previews.stream().anyMatch(p -> p.digest().equals(digest));
        }
        return fact.own;
    }

    public synchronized Snapshot snapshot(String sessionId, String cutoff, int maxMessages, int maxChars) {
        var state = sessions.get(sessionId);
        if (state == null && cutoff == null) return new Snapshot(0, List.of());
        if (state == null || cutoff != null && !state.anchors.containsKey(cutoff))
            throw new IllegalArgumentException("Unknown context_cutoff in this session");
        long version = cutoff == null ? state.version : state.anchors.get(cutoff).version();
        var selectedIds = new HashSet<String>();
        List<Message> selected = new ArrayList<>();
        long lower = Math.max(0, version - WINDOW);
        for (long i = version; i > lower && selected.size() < maxMessages; i--) {
            Fact fact = state.at(i);
            Message message = fact.message;
            if (!selectedIds.add(message.observed().messageId())) continue;
            // Own rows still advance the cutoff and supersede stale revisions.
            // They consume no budget in model context or reply candidates.
            if (fact.own) continue;
            int size = message.observed().rawText().length();
            if (size > maxChars) break;
            selected.add(message);
            maxChars -= size;
        }
        Collections.reverse(selected);
        return new Snapshot(version, selected);
    }
    public synchronized long version(String sessionId) {
        var state = sessions.get(sessionId);
        return state == null ? 0 : state.version;
    }
    public synchronized void result(String sessionId, DraftResult result) {
        var results = session(sessionId).results;
        if (results.size() == MAX_RESULTS) results.removeFirst();
        results.addLast(result);
    }
    public synchronized List<DraftResult> results(String sessionId) {
        var state = sessions.get(sessionId);
        return state == null ? List.of() : List.copyOf(state.results);
    }
    private Fact currentObservation(Session state, Event event, ChatObserved observed) {
        Fact current = state.current.get(observed.messageId());
        if (current == null || current != state.at(state.version)
                || !current.event.equals(event) || !current.message.observed().equals(observed))
            throw new IllegalArgumentException("Observation update must match the current event and revision");
        return current;
    }
}
