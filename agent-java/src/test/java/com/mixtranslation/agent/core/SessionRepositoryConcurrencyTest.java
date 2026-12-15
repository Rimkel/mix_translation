package com.mixtranslation.agent.core;

import com.mixtranslation.agent.input.OcrInputProcessor.PreparedInput;
import com.mixtranslation.agent.protocol.Events.ChatObserved;
import com.mixtranslation.agent.protocol.Events.DraftResult;
import com.mixtranslation.agent.protocol.Events.Event;
import com.mixtranslation.agent.protocol.Events.ExplicitTarget;
import com.mixtranslation.agent.protocol.ProtocolCodec;
import java.util.*;
import java.util.concurrent.*;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;
import static com.mixtranslation.agent.core.SessionRepository.*;

class SessionRepositoryConcurrencyTest {
    private final SessionRepository repository = new SessionRepository();
    private static final ProtocolCodec CODEC = new ProtocolCodec();

    private record Entry(Event event, ChatObserved observation) {}

    private static Entry entry(String session, String eventId, String id, int revision, String text) {
        var observed = new ChatObserved(id, revision, text, "player", null, "ocr", TestFixtures.TIME, .9, null);
        var event = new Event("1.0", "chat.observed", eventId, session, TestFixtures.TIME, null, CODEC.tree(observed));
        return new Entry(event, observed);
    }

    private Entry admit(String eventId, String id, int revision, String text) {
        Entry entry = entry("s", eventId, id, revision, text);
        assertTrue(repository.first(entry.event()));
        assertTrue(repository.observe(entry.event(), entry.observation()));
        return entry;
    }

    private SessionRepository.Snapshot at(String cutoff) {
        return repository.snapshot("s", cutoff, 50, 12000);
    }

    private void complete(Entry entry, String language) {
        repository.completeLanguage(entry.event(), entry.observation(), language);
    }

    private static List<String> texts(SessionRepository.Snapshot snapshot) {
        return snapshot.messages().stream().map(m -> m.observed().rawText()).toList();
    }

    @Test void delayedCompletionFillsOnlyItsOwnRevisionAndNeverMutatesIssuedSnapshots() {
        var first = admit("a", "meal", 1, "Ｈｅｌｌｏ");
        repository.prepared(first.event(), first.observation(), PreparedInput.unchanged("Hello"));
        var second = admit("b", "other", 1, "안녕하세요");
        var frozen = at(null);
        var correction = admit("c", "meal", 2, "こんにちは");
        complete(correction, "ja");
        complete(second, "ko");
        complete(first, "en");

        assertEquals(List.of("und", "und"), frozen.messages().stream().map(SessionRepository.Message::language).toList());
        assertThrows(UnsupportedOperationException.class, () -> frozen.messages().clear());
        assertEquals(2, frozen.version());
        assertEquals(List.of("Ｈｅｌｌｏ", "안녕하세요"), texts(at("b")));
        assertEquals("Hello", at("b").messages().getFirst().prepared().text());
        assertEquals("en", at("a").messages().getFirst().language());
        assertEquals("en", at("b").messages().getFirst().language());
        assertEquals("ko", at("c").messages().getFirst().language());
        assertEquals("ja", at(null).messages().getLast().language());
        assertEquals(3, repository.version("s"));
    }

    @Test void aStaleAliasHasACutoffButCannotWriteToTheAliasedFact() {
        var accepted = admit("a", "m", 2, "yes");
        var duplicate = entry("s", "alias", "m", 2, "yes");
        assertTrue(repository.first(duplicate.event()));
        assertFalse(repository.observe(duplicate.event(), duplicate.observation()));
        assertThrows(IllegalArgumentException.class, () -> complete(duplicate, "en"));
        assertThrows(IllegalArgumentException.class,
                () -> repository.language(duplicate.event(), duplicate.observation(), "en"));
        var next = admit("b", "m", 3, "new");
        assertThrows(IllegalArgumentException.class, () ->
                repository.completeLanguage(accepted.event(), next.observation(), "ja"));
        complete(accepted, "en");
        complete(accepted, "en");
        assertThrows(IllegalArgumentException.class, () -> complete(accepted, "ja"));
        assertEquals(at("a"), at("alias"));
        assertEquals(1, at("alias").version());
        assertEquals("en", at("alias").messages().getFirst().language());
        assertEquals("und", at(null).messages().getFirst().language());
        assertEquals(2, at(null).version());
    }

    @Test void currentOnlySettersRejectEarlierEventsEvenWhenTheirMessageIsStillVisible() {
        var earlier = admit("a", "m1", 1, "hello");
        admit("b", "m2", 1, "world");
        assertThrows(IllegalArgumentException.class, () ->
                repository.language(earlier.event(), earlier.observation(), "en"));
        assertThrows(IllegalArgumentException.class, () ->
                repository.prepared(earlier.event(), earlier.observation(), PreparedInput.unchanged("forged")));
        complete(earlier, "en");
        assertEquals("en", at(null).messages().getFirst().language());
        assertEquals("hello", at(null).messages().getFirst().prepared().text());
    }

    @Test void historicalAndLatestWindowsRespectRevisionOrderAndContiguousRawTextBudgets() {
        admit("a", "m1", 1, "1");
        admit("b", "m2", 1, "2222");
        admit("c", "m1", 2, "33");
        admit("d", "m3", 1, "4");
        assertEquals(List.of("2222", "33", "4"), texts(at(null)));
        var before = repository.snapshot("s", null, 10, 6);
        assertEquals(List.of("33", "4"), texts(before));
        admit("e", "m2", 2, "5");
        assertEquals(before, repository.snapshot("s", "d", 10, 6));
        assertEquals(List.of("2222", "33", "4"), texts(at("d")));
        assertEquals(List.of("1", "2222"), texts(at("b")));
        assertEquals(List.of("33"), texts(repository.snapshot("s", "c", 1, 6)));
        assertTrue(repository.snapshot("s", "c", 3, 1).messages().isEmpty());
        assertEquals(List.of("33", "4", "5"), texts(at(null)));
    }

    @Test void preflightDoesNotClaimAnEventAndChecksIdentityWithinOneSession() {
        var accepted = admit("a", "m1", 1, "one");
        var other = entry("other", "a", "m1", 1, "two");
        var fresh = entry("s", "b", "m2", 1, "three");
        repository.checkConflict(accepted.event());
        repository.checkConflict(other.event());
        repository.checkConflict(fresh.event());
        assertThrows(IllegalArgumentException.class,
                () -> repository.checkConflict(entry("s", "a", "m1", 1, "replacement").event()));
        assertEquals(1, at(null).version());
        assertThrows(IllegalArgumentException.class, () -> at("b"));
        assertTrue(repository.first(fresh.event()));
        assertTrue(repository.first(other.event()));
        assertTrue(repository.observe(other.event(), other.observation()));
        complete(other, "ja");
        assertEquals("und", at(null).messages().getFirst().language());
        assertEquals("ja", repository.snapshot("other", "a", 1, 100).messages().getFirst().language());
    }

    @Test void concurrentAdmissionsAndCompletionsLeaveEveryPrefixReadable() throws Exception {
        var start = new CountDownLatch(1);
        var writes = new ArrayList<Future<?>>();
        try (var pool = Executors.newFixedThreadPool(6)) {
            for (int i = 0; i < 96; i++) {
                String id = Integer.toString(i);
                writes.add(pool.submit(() -> {
                    start.await();
                    var item = admit("e" + id, "m" + id, 1, id);
                    complete(item, "en");
                    return null;
                }));
            }
            start.countDown();
            for (var future : writes) future.get(5, TimeUnit.SECONDS);
        }
        var all = repository.snapshot("s", null, 256, 12000);
        assertEquals(96, all.version());
        assertEquals(96, all.messages().size());
        for (int i = 0; i < all.messages().size(); i++) {
            var message = all.messages().get(i);
            assertEquals("en", message.language());
            String eventId = "e" + message.observed().rawText();
            var prefix = repository.snapshot("s", eventId, 256, 12000);
            assertEquals(i + 1, prefix.version());
            assertEquals(all.messages().subList(0, i+1), prefix.messages());
        }
    }

    @Test void longRunningSessionKeepsTheSameWindowForEveryRetainedCutoffAcrossRingWraps() {
        String previous = null;
        for (int round = 0; round < 24; round++) {
            int end = (round + 1) * WINDOW;
            for (int i = end - WINDOW + 1; i < end; i++)
                admit("e" + i, "m" + i, 1, Integer.toString(i));
            if (previous != null) {
                var retained = repository.snapshot("s", previous, 10000, 1000000);
                assertEquals(WINDOW, retained.messages().size());
                assertEquals(Integer.toString(end - 2 * WINDOW + 1), texts(retained).getFirst());
                assertEquals(Integer.toString(end - WINDOW), texts(retained).getLast());
            }
            admit("e" + end, "m" + end, 1, Integer.toString(end));
            if (previous != null) {
                String expired = previous;
                assertThrows(IllegalArgumentException.class, () -> at(expired));
            }
            previous = "e" + end;
            assertEquals(end, repository.version("s"));
            assertEquals(WINDOW, repository.snapshot("s", null, 10000, 1000000).messages().size());
            assertEquals(at(previous), at(null));
        }
    }

    @Test void staleAliasesCannotGrowUnboundedOrResurrectSupersededRevisions() {
        admit("first", "same", 1, "before");
        admit("next", "same", 3, "corrected");
        for (int i = 0; i < WINDOW - 1; i++) admit("e" + i, "m" + i, 1, "message");
        for (int i = 0; i <= MAX_ANCHORS; i++) {
            var alias = entry("s", "alias" + i, "same", 2, "stale");
            assertTrue(repository.first(alias.event()));
            assertFalse(repository.observe(alias.event(), alias.observation()));
        }
        assertThrows(IllegalArgumentException.class, () -> at("alias0"));
        assertEquals(at(null), at("alias1"));
        assertEquals(WINDOW + 1, repository.version("s"));
        assertEquals("corrected", texts(repository.snapshot("s", "alias1", WINDOW, 12000)).getFirst());
    }

    @Test void resultAndDedupeWindowsExpireIndependently() {
        for (int i = 0; i <= MAX_SEEN; i++) {
            var event = entry("s", "e" + i, "m", 1, "one").event();
            assertTrue(repository.first(event));
            repository.result("s", new DraftResult("draft-" + i, 1, "applied", null, null));
        }
        assertTrue(repository.first(entry("s", "e0", "m", 1, "two").event()));
        assertFalse(repository.first(entry("s", "e2", "m", 1, "one").event()));
        assertThrows(IllegalArgumentException.class, () -> repository.first(entry("s", "e2", "m", 1, "two").event()));
        var retained = repository.results("s");
        assertEquals(MAX_RESULTS, retained.size());
        assertEquals("draft-" + (MAX_SEEN - MAX_RESULTS + 1), retained.getFirst().draftId());
        assertEquals("draft-" + MAX_SEEN, retained.getLast().draftId());
    }

    @Test void inFlightFactsAndDraftSnapshotsSurviveBothSessionPressureAndHistoryEviction() {
        var f = new TestFixtures();
        var workflow = new Workflow(CODEC, repository, TestFixtures::translate, "zh-CN", 32, 12000);
        var first = f.chat("first", "m", 1, "I'm going to eat dinner.", "Mia");
        var delayed = workflow.prepare(List.of(first)).getFirst();
        var request = f.draft("draft", "好", "first", new ExplicitTarget("m", "en"));
        var draft = workflow.prepare(List.of(request)).getFirst();
        var correction = admit("corrected", "m", 2, "こんにちは");
        complete(correction, "ja");
        for (int i = 0; i <= MAX_SEEN; i++) admit("e" + i, "m" + i, 1, "new");
        assertThrows(IllegalArgumentException.class, () -> at("first"));
        assertTrue(workflow.process(first).isEmpty());
        assertTrue(workflow.process(request).isEmpty());
        assertThrows(Workflow.Conflict.class,
                () -> workflow.process(f.chat("first", "m", 1, "changed", "Other")));
        var result = new DraftResult("d", 1, "applied", null, null);
        for (int i = 0; i < MAX_SESSIONS; i++) repository.result("other" + i, result);
        assertTrue(repository.results("other0").isEmpty());
        assertEquals(MAX_SEEN + 3, repository.version("s"));
        var before = at(null);
        assertEquals("ready", delayed.get().orElseThrow().payload().path("status").asText());
        assertEquals(before, at(null), "Delayed completion must never alter a reused ring slot");
        var proposal = draft.get().orElseThrow().payload();
        assertEquals("ready", proposal.path("status").asText());
        assertEquals("Mia", proposal.at("/target/author_hint").asText());
        assertEquals("en", proposal.at("/target/language").asText());
        assertEquals(1, proposal.path("context_version").asInt());
        var expired = workflow.process(f.draft("retry", "好", "first", null)).orElseThrow().payload();
        assertEquals("UNKNOWN_CONTEXT", expired.at("/error/code").asText());
        assertEquals(MAX_SEEN + 3, expired.path("context_version").asLong());
        for (int i = 0; i < MAX_SESSIONS; i++) repository.result("fresh" + i, result);
        assertEquals(0, repository.version("s"), "After work completes the session must be reclaimable");
    }
}
