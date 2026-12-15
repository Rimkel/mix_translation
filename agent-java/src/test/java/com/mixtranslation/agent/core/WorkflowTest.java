package com.mixtranslation.agent.core;

import com.mixtranslation.agent.model.TranslationModel;
import com.mixtranslation.agent.model.ReplyTargetModel;
import com.mixtranslation.agent.protocol.Events.*;
import java.util.*;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class WorkflowTest {
    @Test void invalidObjectDecisionNeverTriggersDraftTranslation() {
        var translationCalls = new AtomicInteger();
        TranslationModel translator = (text, language) -> {
            translationCalls.incrementAndGet();
            return TestFixtures.translate(text, language);
        };
        var f = new TestFixtures(translator, 50, 12000, (text, context) ->
                new ReplyTargetModel.Decision("selected", "not-in-snapshot", "en", List.of("not-in-snapshot"), List.of("not-in-snapshot")));
        f.mealAndShower();
        var p = f.process(f.draft("d-invalid-object", "吃完饭再一起玩。", null, null)).payload();
        assertEquals("needs_selection", p.path("status").asText());
        assertTrue(p.path("translated_text").isNull());
        assertEquals(2, translationCalls.get(), "Only observed chats may have been translated");
    }
    @Test void objectModelFailureProducesSafeSelectionWithoutPrivateExceptionOrDraftTranslation() {
        var translationCalls = new AtomicInteger();
        TranslationModel translator = (text, language) -> {
            translationCalls.incrementAndGet();
            return TestFixtures.translate(text, language);
        };
        var f = new TestFixtures(translator, 50, 12000, (text, context) -> { throw new IllegalStateException("private-key-details"); });
        f.mealAndShower();
        var output = f.process(f.draft("d-object-error", "吃完饭再一起玩。", null, null));
        assertEquals("needs_selection", output.payload().path("status").asText());
        assertEquals(2, translationCalls.get());
        assertFalse(f.codec.write(output).contains("private-key-details"));
    }
    @Test void objectModelReceivesHistoricalRevisionAndNeverLaterFacts() {
        List<List<ReplyTargetModel.ContextMessage>> seen = new ArrayList<>();
        ReplyTargetModel targetModel = (text, context) -> {
            seen.add(context);
            assertThrows(UnsupportedOperationException.class, () -> context.clear());
            var first = context.getFirst();
            return new ReplyTargetModel.Decision("selected", first.messageId(), first.language(),
                    List.of(first.messageId()), List.of(first.messageId()));
        };
        var f = new TestFixtures(TestFixtures::translate, 50, 12000, targetModel);
        f.process(f.chat("e-old", "m1", 1, "I'm going to eat dinner.", "A"));
        f.process(f.draft("d-early", "吃完饭再一起玩。", null, null));
        assertEquals(1, seen.getFirst().size());
        f.process(f.chat("e-correction", "m1", 2, "シャワーを浴びます。", "A"));
        f.process(f.chat("e-later", "m2", 1, "I'm going to eat dinner.", "B"));
        var old = f.process(f.draft("d-old", "吃完饭再一起玩。", "e-old", null));
        assertEquals(2, seen.size());
        for (var snapshot : seen) {
            assertEquals(1, snapshot.size());
            assertEquals("m1", snapshot.getFirst().messageId());
            assertEquals("I'm going to eat dinner.", snapshot.getFirst().rawText());
            assertEquals("en", snapshot.getFirst().language());
        }
        assertEquals(1, old.payload().path("context_version").asLong());
        assertEquals("en", old.payload().path("target").path("language").asText());
    }
    @Test void objectModelSeesOnlyRetainedSessionWindow() {
        var calls = new AtomicInteger();
        var f = new TestFixtures(TestFixtures::translate, 1, 12000, (text, context) -> {
            calls.incrementAndGet();
            assertEquals(1, context.size());
            assertEquals("m2", context.getFirst().messageId());
            return new ReplyTargetModel.Decision("selected", "m2", "ja", List.of("m2"), List.of("m2"));
        });
        f.mealAndShower();
        f.process(f.chat("other", "other-event", "foreign", 1, "Secret unrelated chat", "C"));
        var p = f.process(f.draft("d-window", "洗澡之后一起玩。", null, null)).payload();
        assertEquals("m2", p.path("target").path("message_id").asText());
        assertEquals(1, calls.get());
    }
    @Test void mealResponseChoosesEnglishSpeakerEvenWhenJapaneseSpeakerIsMostRecent() {
        var f = new TestFixtures(); f.mealAndShower();
        var output = f.process(f.draft("d1", "吃饭愉快", null, null));
        assertEquals("draft.proposed", output.type());
        assertEquals("ready", output.payload().path("status").asText());
        assertEquals("m1", output.payload().path("target").path("message_id").asText());
        assertEquals("en", output.payload().path("target").path("language").asText());
        assertEquals("m1", output.payload().path("evidence_message_ids").get(0).asText());
    }
    @Test void shortAmbiguousReplyRequiresSelectionWithoutApplicableTranslation() {
        var f = new TestFixtures(); f.mealAndShower();
        for (String text : new String[]{"好", "我也是"}) {
            var p = f.process(f.draft("d-" + text, text, null, null)).payload();
            assertEquals("needs_selection", p.path("status").asText());
            assertTrue(p.path("translated_text").isNull());
            assertTrue(p.path("target").isNull());
            assertEquals(2, p.path("candidates").size());
        }
    }
    @Test void unrelatedEnglishSubstringDoesNotBecomeMealEvidence() {
        var f = new TestFixtures(); f.mealAndShower();
        for (String reply : new String[]{"Great", "defeat"}) {
            var p = f.process(f.draft("d-" + reply, reply, null, null)).payload();
            assertEquals("needs_selection", p.path("status").asText());
            assertTrue(p.path("translated_text").isNull());
        }
    }
    @Test void explicitObjectAndLanguageOverrideTopic() {
        var f = new TestFixtures(); f.mealAndShower();
        var p = f.process(f.draft("d1", "吃饭愉快", null, new ExplicitTarget("m2", "en"))).payload();
        assertEquals("ready", p.path("status").asText());
        assertEquals("m2", p.path("target").path("message_id").asText());
        assertEquals("B", p.path("target").path("author_hint").asText());
        assertEquals("en", p.path("target").path("language").asText());
    }
    @Test void explicitLanguageWorksWithoutChatHistory() {
        var f = new TestFixtures();
        var p = f.process(f.draft("d1", "好", null, new ExplicitTarget(null, "ja"))).payload();
        assertEquals("ready", p.path("status").asText());
        assertTrue(p.path("target").path("message_id").isNull());
        assertEquals("ja", p.path("target").path("language").asText());
    }
    @Test void multiplePeopleOnSameTopicAreNotResolvedByRecency() {
        var f = new TestFixtures();
        f.process(f.chat("e1", "m1", 1, "Time to eat dinner.", "A"));
        f.process(f.chat("e2", "m2", 1, "ご飯を食べます。", "B"));
        var p = f.process(f.draft("d1", "吃饭愉快", null, null)).payload();
        assertEquals("needs_selection", p.path("status").asText());
        assertEquals(2, p.path("candidates").size());
    }
    @Test void samePlayerMaySwitchLanguageWithoutNameBasedNationalityInference() {
        var f = new TestFixtures();
        f.process(f.chat("e1", "m1", 1, "I am going to eat dinner.", "Tanaka"));
        f.process(f.chat("e2", "m2", 1, "シャワーを浴びます。", "Tanaka"));
        var p = f.process(f.draft("d1", "好", null, new ExplicitTarget("m2", null))).payload();
        assertEquals("ja", p.path("target").path("language").asText());
        var prior = f.process(f.draft("d2", "好", null, new ExplicitTarget("m1", null))).payload();
        assertEquals("en", prior.path("target").path("language").asText());
    }
    @Test void revisionsReplaceFactsAndExactDuplicatesAndStaleRevisionsProduceNoOutput() {
        var f = new TestFixtures();
        Event first = f.chat("e1", "m1", 1, "I am going to eat dinner.", "A");
        f.process(first);
        assertTrue(f.workflow.process(first).isEmpty());
        f.process(f.chat("e2", "m1", 2, "シャワーを浴びます。", "A"));
        assertTrue(f.workflow.process(f.chat("e3", "m1", 1, "Old OCR text", "A")).isEmpty());
        assertEquals(2, f.repository.version("s"));
        var p = f.process(f.draft("d1", "好", null, new ExplicitTarget("m1", null))).payload();
        assertEquals("ja", p.path("target").path("language").asText());
        assertEquals(1, f.repository.snapshot("s", null, 50, 12000).messages().size());
    }
    @Test void eventIdReuseWithDifferentContentIsRejected() {
        var f = new TestFixtures(); f.process(f.chat("e1", "m1", 1, "Hello", "A"));
        assertThrows(IllegalArgumentException.class,
                () -> f.workflow.process(f.chat("e1", "m1", 2, "Changed", "A")));
    }
    @Test void cutoffPinsRevisionAndExcludesSubsequentMessages() {
        var f = new TestFixtures();
        f.process(f.chat("e1", "m1", 1, "I am going to eat dinner.", "A"));
        var early = f.process(f.draft("d1", "吃饭愉快", null, null));
        f.process(f.chat("e2", "m1", 2, "シャワーを浴びます。", "A"));
        f.process(f.chat("e3", "m2", 1, "I will eat lunch.", "B"));
        var p = f.process(f.draft("d2", "吃饭愉快", "e1", null)).payload();
        assertEquals("m1", p.path("target").path("message_id").asText());
        assertEquals("en", p.path("target").path("language").asText());
        assertEquals(1, p.path("context_version").asLong());
        assertEquals("m1", early.payload().path("target").path("message_id").asText());
        assertEquals(1, early.payload().path("context_version").asLong());
    }
    @Test void unknownCutoffFailsInsteadOfUsingNewestContext() {
        var f = new TestFixtures(); f.mealAndShower();
        var p = f.process(f.draft("d1", "吃饭愉快", "future-event", null)).payload();
        assertEquals("failed", p.path("status").asText());
        assertTrue(p.path("translated_text").isNull());
    }
    @Test void boundedContextDoesNotResolveExplicitTargetOutsideVisibleSnapshot() {
        var f = new TestFixtures(TestFixtures::translate, 1, 12000); f.mealAndShower();
        var p = f.process(f.draft("d1", "吃饭愉快", null, new ExplicitTarget("m1", null))).payload();
        assertEquals("failed", p.path("status").asText());
        var bounded = f.repository.snapshot("s", null, 50, 1);
        assertTrue(bounded.messages().isEmpty());
    }
    @Test void sessionsDoNotShareHistoryOrCutoffAnchors() {
        var f = new TestFixtures(); f.mealAndShower();
        var isolated = f.draft("other", "d1", "d", 1, "吃饭愉快", TestFixtures.hash("吃饭愉快"), null, null);
        assertEquals("needs_selection", f.process(isolated).payload().path("status").asText());
        var wrongCutoff = f.draft("other", "d2", "d", 2, "好", TestFixtures.hash("好"), "e1", null);
        assertEquals("failed", f.process(wrongCutoff).payload().path("status").asText());
        // The same producer event ID is valid in a separate session.
        assertEquals("ready", f.process(f.chat("other", "e1", "m1", 1, "Hello", "C")).payload().path("status").asText());
    }
    @Test void modelFailuresAreStructuredAndDoNotDiscardObservedFact() {
        var f = new TestFixtures((text, lang) -> { throw new IllegalStateException("secret-provider-details"); }, 50, 12000);
        var observed = f.process(f.chat("e1", "m1", 1, "Hello", "A"));
        assertEquals("failed", observed.payload().path("status").asText());
        assertEquals(1, f.repository.version("s"));
        assertFalse(f.codec.write(observed).contains("secret-provider-details"));
        var draft = f.process(f.draft("d1", "好", null, new ExplicitTarget(null, "en")));
        assertEquals("failed", draft.payload().path("status").asText());
        assertFalse(f.codec.write(draft).contains("secret-provider-details"));
    }
    @Test void emptyTextAndMalformedLanguageFromModelCannotBecomeReady() {
        for (TranslationModel.Translation output : new TranslationModel.Translation[]{
                new TranslationModel.Translation("  ", "en"),
                new TranslationModel.Translation("hello", "not_a_language"),
                new TranslationModel.Translation("hello", null)}) {
            var f = new TestFixtures((text, lang) -> output, 50, 12000);
            var p = f.process(f.draft("d1", "好", null, new ExplicitTarget(null, "en"))).payload();
            assertEquals("failed", p.path("status").asText());
        }
    }
    @Test void draftIdentityVersionHashAndRequestAreEchoedWithoutNormalization() {
        var f = new TestFixtures();
        String original = "  好\r\n我也是\n ";
        String hash = TestFixtures.hash(original);
        Event request = f.draft("s", "d1", "draft-007", 17, original, hash, null, new ExplicitTarget(null, "en"));
        var response = f.process(request);
        assertEquals(request.requestId(), response.requestId());
        assertEquals("draft-007", response.payload().path("draft_id").asText());
        assertEquals(17, response.payload().path("draft_version").asInt());
        assertEquals(hash, response.payload().path("original_text_sha256").asText());
        assertTrue(f.workflow.process(request).isEmpty());
        assertNotEquals(hash, TestFixtures.hash(original.strip()));
    }
    @Test void mismatchedHashFailsAndEchoesTheSubmittedHash() {
        var f = new TestFixtures();
        String submitted = "0".repeat(64);
        var p = f.process(f.draft("s", "d1", "d", 3, "好", submitted, null, new ExplicitTarget(null, "en"))).payload();
        assertEquals("failed", p.path("status").asText());
        assertEquals(submitted, p.path("original_text_sha256").asText());
        assertEquals(3, p.path("draft_version").asInt());
    }
    @Test void proposalAndAppliedResultNeverBecomeSentChatHistory() {
        var f = new TestFixtures(); f.mealAndShower();
        f.process(f.draft("d1", "吃饭愉快", null, null));
        var result = f.event("draft.result", "r1", "s", "request-d1", new DraftResult("draft-1", 1, "applied", null, null));
        assertTrue(f.workflow.process(result).isEmpty());
        assertEquals(2, f.repository.version("s"));
        assertEquals(2, f.repository.snapshot("s", null, 50, 12000).messages().size());
        assertEquals(1, f.repository.results("s").size());
        assertTrue(f.workflow.process(result).isEmpty());
        assertEquals(1, f.repository.results("s").size());
    }
    @Test void malformedWireEventsAreRejectedBeforeWorkflow() {
        var f = new TestFixtures();
        Event valid = f.chat("e1", "m1", 1, "Hello", "A");
        String wire;
        try { wire = f.codec.mapper().writeValueAsString(valid); }
        catch (Exception e) { throw new AssertionError(e); }
        String finalWire = wire;
        assertThrows(IllegalArgumentException.class, () -> f.codec.read(finalWire + " {}"));
        assertThrows(IllegalArgumentException.class, () -> f.codec.read(finalWire.replace("2026-10-31T12:00:00+08:00", "2026-10-31T12:00:00")));
        assertThrows(IllegalArgumentException.class, () -> f.codec.read(finalWire.replace("\"revision\":1", "\"revision\":0")));
        assertThrows(IllegalArgumentException.class, () -> f.codec.read(finalWire.replace("\"type\":\"chat.observed\"", "\"type\":\"desktop.execute\"")));
    }
}
