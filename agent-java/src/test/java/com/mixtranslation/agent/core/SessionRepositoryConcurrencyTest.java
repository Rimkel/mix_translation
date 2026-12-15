package com.mixtranslation.agent.core;

import com.mixtranslation.agent.input.OcrInputProcessor.PreparedInput;
import com.mixtranslation.agent.protocol.Events.ChatObserved;
import com.mixtranslation.agent.protocol.Events.Event;
import com.mixtranslation.agent.protocol.ProtocolCodec;
import java.util.*;
import java.util.concurrent.*;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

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
}
