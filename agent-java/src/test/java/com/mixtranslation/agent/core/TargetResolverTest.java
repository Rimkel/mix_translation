package com.mixtranslation.agent.core;

import com.mixtranslation.agent.model.ReplyTargetModel;
import com.mixtranslation.agent.model.ReplyTargetModel.Decision;
import com.mixtranslation.agent.protocol.Events.*;
import java.util.*;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class TargetResolverTest {
    private static final String DRAFT = "吃完饭再一起玩。";
    private DraftRequested draft(String text, ExplicitTarget explicit) {
        return new DraftRequested("d", 1, text, TestFixtures.hash(text), "zh-CN", null, explicit, null);
    }
    private SessionRepository.Message message(String id, String text, String author, String language) {
        return new SessionRepository.Message(new ChatObserved(id, 1, text, author, "party", "fixture",
                TestFixtures.TIME, null, null), language);
    }
    private SessionRepository.Snapshot context() {
        return new SessionRepository.Snapshot(2, List.of(
                message("m1", "I'm going to eat dinner.", "A", "en"),
                message("m2", "シャワーを浴びます。", "B", "ja")));
    }
    private Decision selected(String id, String language) {
        return new Decision("selected", id, language, List.of(id), List.of(id));
    }
    private TargetResolver resolver(Decision response) {
        return new TargetResolver((text, messages) -> response);
    }
    private void assertSafeSelection(TargetResolver.Resolution result, SessionRepository.Snapshot snapshot) {
        assertNull(result.target());
        Set<String> allowed = new HashSet<>(snapshot.messages().stream().map(m -> m.observed().messageId()).toList());
        assertTrue(result.candidates().stream().allMatch(t -> allowed.contains(t.messageId())));
        assertTrue(allowed.containsAll(result.evidence()));
        assertEquals(result.candidates().size(), result.candidates().stream().map(Target::messageId).distinct().count());
    }
    @Test void explicitMessageAndLanguageBypassModel() {
        var resolver = new TargetResolver((text, messages) -> { fail("Explicit choice must bypass model"); return null; });
        var result = resolver.resolve(draft(DRAFT, new ExplicitTarget("m2", "en-US")), context());
        assertEquals(new Target("m2", "B", "en-US"), result.target());
        assertEquals(List.of("m2"), result.evidence());
    }
    @Test void explicitLanguageOnlyBypassesModelEvenWithoutContext() {
        var resolver = new TargetResolver((text, messages) -> { fail("Explicit language must bypass model"); return null; });
        var result = resolver.resolve(draft("好", new ExplicitTarget(null, "ja")), new SessionRepository.Snapshot(0, List.of()));
        assertEquals(new Target(null, null, "ja"), result.target());
        assertTrue(result.evidence().isEmpty());
    }
    @Test void explicitMessageWithoutLanguageUsesObservedLanguageAndRejectsUnavailableMessage() {
        var resolver = new TargetResolver((text, messages) -> { fail("Explicit object must bypass model"); return null; });
        assertEquals("ja", resolver.resolve(draft(DRAFT, new ExplicitTarget("m2", null)), context()).target().language());
        assertThrows(IllegalArgumentException.class,
                () -> resolver.resolve(draft(DRAFT, new ExplicitTarget("missing", null)), context()));
    }
    @Test void validSelectionUsesSnapshotAuthorAndExactKnownLanguage() {
        var result = resolver(selected("m1", "en")).resolve(draft(DRAFT, null), context());
        assertEquals(new Target("m1", "A", "en"), result.target());
        assertEquals(List.of("m1"), result.evidence());
        assertTrue(result.candidates().isEmpty());
    }
    @Test void languageComparisonAcceptsCaseButNotDifferentRegionOrBaseOnly() {
        var snapshot = new SessionRepository.Snapshot(1, List.of(message("m1", "Dinner time", "A", "en-US")));
        var valid = resolver(selected("m1", "EN-us")).resolve(draft(DRAFT, null), snapshot);
        assertNotNull(valid.target());
        assertTrue(valid.target().language().equalsIgnoreCase("en-US"));
        for (String language : List.of("en", "en-GB", "ja", "not_a_language"))
            assertSafeSelection(resolver(selected("m1", language)).resolve(draft(DRAFT, null), snapshot), snapshot);
    }
    @Test void inventedTargetCandidateOrEvidenceCannotEscapeSnapshot() {
        for (Decision response : List.of(
                selected("desktop.execute", "en"),
                new Decision("selected", "m1", "en", List.of("m1", "future"), List.of("m1")),
                new Decision("selected", "m1", "en", List.of("m1"), List.of("outside")),
                new Decision("ambiguous", null, null, List.of("m1"), List.of("m1", "outside")))) {
            assertSafeSelection(resolver(response).resolve(draft(DRAFT, null), context()), context());
        }
    }
    @Test void selectedRequiresItsOwnEvidenceAndOneMatchingCandidate() {
        for (Decision response : List.of(
                new Decision("selected", "m1", "en", List.of(), List.of("m1")),
                new Decision("selected", "m1", "en", List.of("m2"), List.of("m1")),
                new Decision("selected", "m1", "en", List.of("m1"), List.of()),
                new Decision("selected", "m1", "en", List.of("m1"), List.of("m2")),
                new Decision("selected", "m1", "en", List.of("m1"), List.of("m1", "m2")),
                new Decision("selected", "m1", "en", List.of("m1"), List.of("m1", "m1")))) {
            assertSafeSelection(resolver(response).resolve(draft(DRAFT, null), context()), context());
        }
    }
    @Test void unknownSourceLanguageCannotBecomeAutomaticEvenIfModelInventsKnownLanguage() {
        var snapshot = new SessionRepository.Snapshot(2, List.of(
                message("m1", "???", "EnglishPlayer", "und"),
                message("m2", "Time for a shower", "B", "en")));
        for (String language : List.of("en", "und"))
            assertSafeSelection(resolver(selected("m1", language)).resolve(draft(DRAFT, null), snapshot), snapshot);
    }
    @Test void malformedDecisionStructuresFallBackWithoutThrowing() {
        List<Decision> malformed = Arrays.asList(null,
                new Decision(null, "m1", "en", List.of("m1"), List.of("m1")),
                new Decision("execute", "m1", "en", List.of("m1"), List.of("m1")),
                new Decision("selected", null, "en", List.of("m1"), List.of("m1")),
                new Decision("selected", "m1", null, List.of("m1"), List.of("m1")),
                new Decision("selected", "m1", "en", null, List.of("m1")),
                new Decision("selected", "m1", "en", List.of("m1"), null),
                new Decision("selected", "m1", "en", Arrays.asList("m1", null), List.of("m1")),
                new Decision("ambiguous", "m1", "en", List.of("m1"), List.of("m1", "m2")),
                new Decision("ambiguous", null, null, List.of("m1"), List.of("m1", "m1")));
        for (Decision response : malformed)
            assertSafeSelection(resolver(response).resolve(draft(DRAFT, null), context()), context());
    }
    @Test void validAmbiguityRetainsOnlySnapshotCandidatesWithoutAutomaticTarget() {
        var response = new Decision("ambiguous", null, null, List.of("m1", "m2"), List.of("m1", "m2"));
        var result = resolver(response).resolve(draft(DRAFT, null), context());
        assertSafeSelection(result, context());
        assertEquals(Set.of("m1", "m2"), new HashSet<>(result.candidates().stream().map(Target::messageId).toList()));
    }
    @Test void blankShortGenericRepliesAndEmptyContextDoNotCallModel() {
        var calls = new AtomicInteger();
        var resolver = new TargetResolver((text, messages) -> { calls.incrementAndGet(); return selected("m1", "en"); });
        for (String text : List.of("", "  ", "好", "我也是", "OK", "Me too"))
            assertSafeSelection(resolver.resolve(draft(text, null), context()), context());
        var empty = new SessionRepository.Snapshot(0, List.of());
        assertSafeSelection(resolver.resolve(draft(DRAFT, null), empty), empty);
        assertEquals(0, calls.get());
    }
    @Test void modelFailureFallsBackToSelection() {
        var resolver = new TargetResolver((text, messages) -> { throw new IllegalStateException("private response"); });
        assertSafeSelection(resolver.resolve(draft(DRAFT, null), context()), context());
    }
    @Test void modelReceivesImmutableSnapshotContentWithoutAuthorBasedLanguageInference() {
        var calls = new AtomicInteger();
        var resolver = new TargetResolver((text, messages) -> {
            calls.incrementAndGet();
            assertEquals(DRAFT, text);
            assertEquals(2, messages.size());
            assertEquals(new ReplyTargetModel.ContextMessage("m1", "I'm going to eat dinner.", "A", "party", "en"), messages.getFirst());
            assertThrows(UnsupportedOperationException.class, () -> messages.add(messages.getFirst()));
            return selected("m1", "en");
        });
        assertNotNull(resolver.resolve(draft(DRAFT, null), context()).target());
        assertEquals(1, calls.get());
    }
}
