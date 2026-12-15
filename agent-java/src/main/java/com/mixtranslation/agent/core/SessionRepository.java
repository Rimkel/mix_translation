package com.mixtranslation.agent.core;

import com.mixtranslation.agent.protocol.Events.*;
import com.mixtranslation.agent.input.OcrInputProcessor.PreparedInput;
import com.mixtranslation.agent.input.OcrSpeaker;
import com.mixtranslation.agent.input.OcrInputProcessor;
import java.util.*;
import java.util.concurrent.TimeUnit;
import java.util.function.LongSupplier;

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
    private static final int MAX_PREVIEWS = 16;
    private static final long PREVIEW_TTL = TimeUnit.MINUTES.toNanos(2);
    private static final class Session {
        final Map<String, Event> seen = new HashMap<>();
        final LinkedHashMap<String, Fact> current = new LinkedHashMap<>();
        final List<Fact> history = new ArrayList<>();
        // A cutoff is a prefix length. Stale observations can name the same prefix.
        final Map<String, Integer> anchors = new HashMap<>();
        final List<DraftResult> results = new ArrayList<>();
        final Deque<Preview> previews = new ArrayDeque<>();

        void prune(long now) {
            while (!previews.isEmpty() && now - previews.getFirst().created() >= PREVIEW_TTL)
                previews.removeFirst();
        }
    }
    private final Map<String, Session> sessions = new HashMap<>();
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

    private Session session(String id) { return sessions.computeIfAbsent(id, key -> new Session()); }

    /** Validate an entire batch under the admission lock before registering any event. */
    synchronized void checkConflict(Event event) {
        var state = sessions.get(event.sessionId());
        if (state == null) return;
        Event previous = state.seen.get(event.eventId());
        if (previous != null && !previous.equals(event)) throw new IllegalArgumentException("Conflicting event_id");
    }

    public synchronized boolean first(Event event) {
        var state = session(event.sessionId());
        Event previous = state.seen.putIfAbsent(event.eventId(), event);
        if (previous != null && !previous.equals(event)) throw new IllegalArgumentException("Conflicting event_id");
        return previous == null;
    }
    public synchronized boolean observe(Event event, ChatObserved observed) {
        var state = session(event.sessionId());
        if (state.anchors.containsKey(event.eventId())) return false;
        var previous = state.current.get(observed.messageId());
        if (previous != null && previous.message.observed().revision() >= observed.revision()) {
            state.anchors.put(event.eventId(), state.history.size());
            return false;
        }
        var fact = new Fact(event, observed);
        state.current.putLast(observed.messageId(), fact);
        state.history.add(fact);
        state.anchors.put(event.eventId(), state.history.size());
        return true;
    }
    public synchronized void language(Event event, ChatObserved observed, String language) {
        currentObservation(session(event.sessionId()), event, observed).setLanguage(language);
    }

    /** A model may only complete its own admitted revision, even after a correction. */
    synchronized void completeLanguage(Event event, ChatObserved observed, String language) {
        var state = session(event.sessionId());
        Integer prefix = state.anchors.get(event.eventId());
        if (prefix == null || prefix == 0)
            throw new IllegalArgumentException("Unknown observation event");
        Fact fact = state.history.get(prefix - 1);
        // Stale aliases have a valid cutoff but did not produce the fact.
        if (!fact.event.equals(event) || !fact.message.observed().equals(observed))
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
        var state = session(sessionId);
        int version = cutoff == null ? state.history.size() : state.anchors.getOrDefault(cutoff, -1);
        if (version < 0) throw new IllegalArgumentException("Unknown context_cutoff in this session");
        // Latest reads use the compact active index. Historical reads skip replaced
        // revisions while walking back only as far as the requested window needs.
        boolean latest = version == state.history.size();
        Iterator<Fact> facts = latest ? state.current.reversed().values().iterator()
                : state.history.subList(0, version).reversed().iterator();
        Set<String> selectedIds = latest ? null : new HashSet<>();
        List<Message> selected = new ArrayList<>();
        while (selected.size() < maxMessages && facts.hasNext()) {
            Fact fact = facts.next();
            Message message = fact.message;
            if (!latest && !selectedIds.add(message.observed().messageId())) continue;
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
    public synchronized long version(String sessionId) { return session(sessionId).history.size(); }
    public synchronized void result(String sessionId, DraftResult result) { session(sessionId).results.add(result); }
    public synchronized List<DraftResult> results(String sessionId) { return List.copyOf(session(sessionId).results); }
    private Fact currentObservation(Session state, Event event, ChatObserved observed) {
        Fact current = state.current.get(observed.messageId());
        if (current == null || current != state.history.getLast()
                || !current.event.equals(event) || !current.message.observed().equals(observed))
            throw new IllegalArgumentException("Observation update must match the current event and revision");
        return current;
    }
}
