package com.mixtranslation.agent.core;

import com.mixtranslation.agent.model.ReplyTargetModel;
import com.mixtranslation.agent.model.TranslationModel;
import com.mixtranslation.agent.model.TranslationRequest;
import com.mixtranslation.agent.glossary.GameGlossary;
import com.mixtranslation.agent.protocol.Events.*;
import java.util.*;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

/** Checks the exact immutable inputs crossing the workflow-to-translation boundary. */
class ContextualWorkflowTest {
    private static final class RecordingTranslator implements TranslationModel {
        final List<TranslationRequest> calls = new ArrayList<>();
        @Override public Translation translate(String text, String targetLanguage) {
            throw new AssertionError("Workflow must send a TranslationRequest");
        }
        @Override public Translation translate(TranslationRequest request) {
            calls.add(request);
            return TestFixtures.translate(request.text(), request.targetLanguage());
        }
        TranslationRequest last() { return calls.getLast(); }
    }
    private TestFixtures fixtures(RecordingTranslator translator) {
        return new TestFixtures(translator, 50, 30000, (text, context) -> {
            throw new AssertionError("These cases use explicit targets");
        });
    }
    private Event observed(TestFixtures f, String session, String event, String message, int revision,
                           String text, String channel) {
        return f.event("chat.observed", event, session, null,
                new ChatObserved(message, revision, text, "Player", channel, "fixture", TestFixtures.TIME, null, null));
    }
    private List<String> ids(TranslationRequest request) {
        return request.context().stream().map(TranslationRequest.ContextMessage::messageId).toList();
    }

    @Test void translationReceivesCutoffRevisionWithoutFutureOrOtherSessionFacts() {
        var translator = new RecordingTranslator();
        var f = fixtures(translator);
        f.process(observed(f, "s", "e0", "m0", 1, "I will meet you at the gate.", "party"));
        f.process(observed(f, "s", "e1", "m1", 1, "I need two healing potions.", "party"));
        f.process(observed(f, "s", "e2", "m1", 2, "シャワーを浴びます。", "party"));
        f.process(observed(f, "s", "e3", "later", 1, "A later message must not leak.", "party"));
        f.process(observed(f, "other", "other-event", "foreign", 1, "Unrelated session secret.", "party"));
        var output = f.process(f.draft("d1", "我带两瓶治疗药水过来。", "e1", new ExplicitTarget("m1", null)));
        var request = translator.last();
        assertEquals("draft", request.mode());
        assertEquals("zh-CN", request.sourceLanguageHint());
        assertEquals("en", request.targetLanguage());
        assertEquals("m1", request.replyToMessageId());
        assertEquals(2, request.contextVersion());
        assertEquals(2, output.payload().path("context_version").asLong());
        assertEquals(List.of("m0", "m1"), ids(request));
        var selected = request.context().stream().filter(m -> m.messageId().equals("m1")).findFirst().orElseThrow();
        assertEquals(1, selected.revision());
        assertEquals("I need two healing potions.", selected.rawText());
        assertEquals("en", selected.language());
        assertEquals(Set.of("m0", "m1"), new HashSet<>(ids(request)));
        f.process(observed(f, "s", "e4", "m0", 2, "Changed much later.", "party"));
        assertEquals("I will meet you at the gate.", request.context().stream().filter(m -> m.messageId().equals("m0")).findFirst().orElseThrow().rawText());
    }

    @Test void selectedMessageAndEvidenceTakePriorityOverOtherPrecedingContext() {
        var translator = new RecordingTranslator();
        var f = new TestFixtures(translator, 50, 30000, (text, context) ->
                new ReplyTargetModel.Decision("selected", "m4", "en", List.of("m2", "m4"), List.of("m4")));
        for (int i = 1; i <= 5; i++)
            f.process(observed(f, "s", "e" + i, "m" + i, 1, "Context message " + i, "party"));
        f.process(f.draft("d-priority", "我会带药水过来帮你。", null, null));
        var request = translator.last();
        assertEquals(List.of("m1", "m2", "m3", "m4"), ids(request));
        assertFalse(ids(request).contains("m5"), "Unrelated messages after the selected message should not be injected");
        assertTrue(ids(request).containsAll(List.of("m1", "m3")));
    }

    @Test void laterSameChannelFactIsIncludedOnlyWhenItIsValidatedEvidence() {
        var translator = new RecordingTranslator();
        var f = new TestFixtures(translator, 50, 30000, (text, context) ->
                new ReplyTargetModel.Decision("selected", "m2", "en", List.of("m2", "m4", "m5"), List.of("m2")));
        for (int i = 1; i <= 5; i++)
            f.process(observed(f, "s", "e" + i, "m" + i, 1, "Context message " + i, i == 5 ? "trade" : "party"));
        f.process(f.draft("d-later-evidence", "我会带药水来帮你。", null, null));
        assertEquals(List.of("m1", "m2", "m4"), ids(translator.last()));
    }

    @Test void explicitLanguageOnlySuppliesNoRecipientContext() {
        var translator = new RecordingTranslator();
        var f = fixtures(translator);
        f.mealAndShower();
        f.process(f.draft("d-language-only", "好，我马上到。", null, new ExplicitTarget(null, "ko")));
        var request = translator.last();
        assertEquals("ko", request.targetLanguage());
        assertNull(request.replyToMessageId());
        assertTrue(request.context().isEmpty());
        assertEquals(2, request.contextVersion());
    }

    @Test void quickDraftExposesOnlyCurrentTextAndLanguageToTranslator() {
        var translator = new RecordingTranslator();
        var f = fixtures(translator); // Any call to the reply model fails this test.
        f.process(f.chat("live", "e1", "player-message", 1, "PRIVATE-MARKER", "Mia"));
        f.process(f.chat("live", "e2", "player-message2", 1, "もう寝ます。おやすみ！", "ユキ"));
        for (String language : List.of("en", "ja", "ko")) {
            var output = f.process(f.draft("quick-abc", "d-" + language, "draft", 1,
                    "晚安", TestFixtures.hash("晚安"), null, new ExplicitTarget(null, language)));
            var proposal = f.codec.payload(output, DraftProposed.class);
            assertEquals(new Target(null, null, language), proposal.target());
            assertEquals(List.of(), proposal.evidenceMessageIds());
            assertEquals(0, proposal.contextVersion());
            var request = translator.last();
            assertEquals(TranslationRequest.simple("晚安", language), request);
            assertFalse(f.codec.tree(request).toString().contains("PRIVATE-MARKER"));
        }
        assertEquals(5, translator.calls.size());
        assertEquals(2, f.repository.version("live"));
        assertEquals(0, f.repository.version("quick-abc"));
    }

    @Test void quickSessionRejectsObservationsMisroutedRequestsAndUnsafeTextBeforeModelCall() {
        var translator = new RecordingTranslator();
        var f = fixtures(translator);
        String quick = "quick-abc";
        assertThrows(IllegalArgumentException.class, () ->
                f.process(f.chat(quick, "e1", "id", 1, "PRIVATE-MARKER", "Mia")));
        int id = 0;
        for (var target : Arrays.asList(null, new ExplicitTarget("id", "en"),
                new ExplicitTarget(null, null), new ExplicitTarget(null, "fr"))) {
            var output = f.process(f.draft(quick, "d-" + id++, "draft", 1, "晚安", TestFixtures.hash("晚安"), null, target));
            assertEquals("TARGET_UNAVAILABLE", output.payload().at("/error/code").asText());
        }
        var choice = new ExplicitTarget(null, "ja");
        for (String text : List.of("晚\n安", "晚\r安", "晚\u2028安", "晚\t安")) {
            var output = f.process(f.draft(quick, "d-" + id++, "draft", 1, text, TestFixtures.hash(text), null, choice));
            assertEquals("INVALID_DRAFT", output.payload().at("/error/code").asText());
        }
        assertEquals("UNKNOWN_CONTEXT", f.process(f.draft(quick, "bad-cutoff", "draft", 1,
                "晚安", TestFixtures.hash("晚安"), "e1", choice)).payload().at("/error/code").asText());
        assertEquals("HASH_MISMATCH", f.process(f.draft(quick, "bad-hash", "draft", 1,
                "晚安", TestFixtures.hash("bad"), null, choice)).payload().at("/error/code").asText());
        assertTrue(translator.calls.isEmpty());
        assertEquals(0, f.repository.version(quick));
    }

    @Test void quickModelCannotProposeMultilineTextOrAffectEchoDetection() {
        var f = new TestFixtures((text, language) ->
                new TranslationModel.Translation(text.equals("晚安") ? "Good night!" : "OK\nEnter", "zh-CN"), 32, 12000);
        String quick = "quick-abc";
        var choice = new ExplicitTarget(null, "en");
        f.process(f.draft(quick, "d1", "draft", 1, "晚安", TestFixtures.hash("晚安"), null, choice));
        var failed = f.process(f.draft(quick, "d2", "draft", 2, "好", TestFixtures.hash("好"), null, choice));
        assertEquals("failed", failed.payload().path("status").asText());
        assertTrue(failed.payload().path("translated_text").isNull());
        // Probe the repository directly: no digest from the standalone translation may suppress this row.
        var observed = new ChatObserved("x", 1, "Me: Good night!", null, null, "ocr", TestFixtures.TIME, .9, null);
        var event = f.event("chat.observed", "echo", quick, null, observed);
        assertTrue(f.repository.observe(event, observed));
        assertFalse(f.repository.prepared(event, observed,
                com.mixtranslation.agent.input.OcrInputProcessor.PreparedInput.unchanged(observed.rawText())));
    }

    @Test void noContextReturnsEmptyChoicesAndOfflineSampleCanBeRetriedInKorean() {
        var f = new TestFixtures(new com.mixtranslation.agent.model.MockTranslationModel(), 32, 12000);
        var empty = f.process(f.draft("d1", "好", null, null)).payload();
        assertEquals("needs_selection", empty.path("status").asText());
        assertTrue(empty.path("translated_text").isNull());
        assertTrue(empty.path("target").isNull());
        assertTrue(empty.path("candidates").isArray() && empty.path("candidates").isEmpty());
        for (var sample : Map.of("晚安", "잘 자요!", "好", "좋아요.", "吃完饭再一起玩", "다 먹고 나서 같이 놀아요.").entrySet()) {
            String text = sample.getKey();
            var retry = f.draft("quick-abc", "d-" + text, "draft", 2,
                    text, TestFixtures.hash(text), null, new ExplicitTarget(null, "ko"));
            assertEquals(sample.getValue(), f.process(retry).payload().path("translated_text").asText());
        }
    }

    @Test void inboundUsesPriorSameChannelFactsAndExcludesSelfIncludingOldRevision() {
        var translator = new RecordingTranslator();
        var f = fixtures(translator);
        f.process(observed(f, "s", "e1", "self", 1, "Old OCR text.", "party"));
        f.process(observed(f, "s", "e2", "prior", 1, "I need a shield.", "party"));
        f.process(observed(f, "s", "e3", "different-channel", 1, "Trade channel secret.", "trade"));
        f.process(observed(f, "other", "e4", "different-session", 1, "Other session secret.", "party"));
        f.process(observed(f, "s", "e5", "self", 2, "Corrected OCR text.", "party"));
        var request = translator.last();
        assertEquals("observed", request.mode());
        assertEquals("und", request.sourceLanguageHint());
        assertEquals(3, request.contextVersion(), "Inbound context version is fixed before the current observation is accepted");
        assertNull(request.replyToMessageId());
        assertEquals(List.of("prior"), ids(request));
        assertEquals("Corrected OCR text.", request.text());
        assertEquals("zh-CN", request.targetLanguage());
        assertTrue(request.context().stream().allMatch(m -> "party".equals(m.channelHint())));
    }

    @Test void outboundExcludesOtherChannelsEvenWhenTheyAreRecent() {
        var translator = new RecordingTranslator();
        var f = fixtures(translator);
        f.process(observed(f, "s", "e1", "party-before", 1, "Bring the medicine here.", "party"));
        f.process(observed(f, "s", "e2", "trade-before", 1, "Sell two shields.", "trade"));
        f.process(observed(f, "s", "e3", "selected", 1, "I need healing potions.", "party"));
        f.process(observed(f, "s", "e4", "trade-after", 1, "Other channel again.", "trade"));
        f.process(f.draft("d-channel", "我带两瓶药水来。", null, new ExplicitTarget("selected", null)));
        assertEquals(Set.of("selected", "party-before"), new HashSet<>(ids(translator.last())));
    }

    @Test void translationContextIsBoundedAndPreservesSelectedEvidencePriority() {
        var translator = new RecordingTranslator();
        var f = new TestFixtures(translator, 50, 30000, (text, context) ->
                new ReplyTargetModel.Decision("selected", "m10", "en", List.of("m1", "m10"), List.of("m10")));
        for (int i = 1; i <= 10; i++)
            f.process(observed(f, "s", "e" + i, "m" + i, 1, "x".repeat(700), "party"));
        f.process(f.draft("d-bounded", "我带两瓶药水来。", null, null));
        var request = translator.last();
        assertEquals(List.of("m1", "m4", "m5", "m6", "m7", "m8", "m9", "m10"), ids(request));
        assertEquals(8, request.context().size());
        assertTrue(request.context().stream().mapToInt(m -> m.rawText().length()).sum() <= 6000);
        for (var call : translator.calls) {
            assertTrue(call.context().size() <= 8);
            assertTrue(call.context().stream().mapToInt(m -> m.rawText().length()).sum() <= 6000);
        }
    }

    @Test void contextCharacterBudgetRetainsWholeMessages() {
        var translator = new RecordingTranslator();
        var f = fixtures(translator);
        for (int i = 1; i <= 5; i++)
            f.process(observed(f, "s", "e" + i, "m" + i, 1, "x".repeat(2000), "party"));
        f.process(f.draft("d-char-limit", "我带药水来。", null, new ExplicitTarget("m5", "en")));
        var request = translator.last();
        assertTrue(ids(request).contains("m5"));
        assertTrue(request.context().size() <= 3);
        assertTrue(request.context().stream().allMatch(m -> m.rawText().length() == 2000));
        assertTrue(request.context().stream().mapToInt(m -> m.rawText().length()).sum() <= 6000);
    }

    @Test void glossaryTermsAreMatchedFromSourceNotOnlyFromSurroundingMessages() {
        var translator = new RecordingTranslator();
        var f = fixtures(translator);
        f.process(observed(f, "s", "e1", "selected", 1, "I need healing potions and a shield.", "party"));
        var observedRequest = translator.last();
        assertTrue(observedRequest.terms().stream().anyMatch(t -> t.id().equals("healing_potion") && t.targetText().equals("治疗药水")));
        f.process(f.draft("d-no-source-term", "我马上到。", null, new ExplicitTarget("selected", "en")));
        assertTrue(translator.last().terms().isEmpty(), "Context terms must not be added to unrelated source text");
        f.process(f.draft("d-with-source-term", "我有治疗药水。", null, new ExplicitTarget("selected", "en")));
        var request = translator.last();
        assertEquals(List.of("healing_potion"), request.terms().stream().map(TranslationRequest.Term::id).toList());
        assertEquals("healing potion", request.terms().getFirst().targetText());
        assertFalse(request.glossaryVersion().isBlank());
        assertEquals(observedRequest.glossaryVersion(), request.glossaryVersion());
    }

    @Test void capturedContextAndGlossaryCollectionsCannotBeMutated() {
        var translator = new RecordingTranslator();
        var f = fixtures(translator);
        f.process(observed(f, "s", "e1", "selected", 1, "I need healing potions.", "party"));
        f.process(f.draft("d-immutable", "我有治疗药水。", null, new ExplicitTarget("selected", "en")));
        var request = translator.last();
        assertThrows(UnsupportedOperationException.class, () -> request.context().clear());
        assertThrows(UnsupportedOperationException.class, () -> request.terms().clear());
        assertThrows(UnsupportedOperationException.class, () -> request.terms().getFirst().sourceForms().clear());
    }

    @Test void oversizedSelectedMessageFailsSafelyWithoutTranslatingDraft() {
        var translator = new RecordingTranslator();
        var f = fixtures(translator);
        f.process(observed(f, "s", "e1", "oversized", 1, "x".repeat(6001), "party"));
        assertEquals(1, translator.calls.size());
        var output = f.process(f.draft("d-oversized", "我马上到。", null, new ExplicitTarget("oversized", "en")));
        assertEquals("failed", output.payload().path("status").asText());
        assertTrue(output.payload().path("translated_text").isNull());
        assertEquals(1, translator.calls.size(), "Do not send incomplete recipient context to translation");
    }

    @Test void nativeLanguageHintDoesNotOverrideActualSourceDetection() {
        var translator = new RecordingTranslator();
        var f = fixtures(translator);
        f.process(observed(f, "s", "e1", "m1", 1, "Hello!", "party"));
        assertEquals("en", f.repository.snapshot("s", null, 50, 30000).messages().getFirst().language());
        var output = f.process(f.draft("d-hint", "I need healing potions.", null, new ExplicitTarget(null, "ja")));
        assertEquals("ready", output.payload().path("status").asText());
        assertEquals("zh-CN", translator.last().sourceLanguageHint());
        assertTrue(translator.last().terms().stream().anyMatch(t -> t.id().equals("healing_potion")),
                "A Chinese native-language hint must not suppress terms present in an English draft");
        assertEquals("ja", output.payload().path("target").path("language").asText());
    }

    @Test void blankObservedFactDoesNotPoisonLaterObservationOrDraftContext() {
        var translator = new RecordingTranslator();
        var f = fixtures(translator);
        var blank = f.process(observed(f, "s", "e-blank", "blank", 1, " \t\r\n ", "party"));
        assertEquals("failed", blank.payload().path("status").asText());
        assertEquals(1, f.repository.version("s"), "Failed translation still records the observation");
        assertTrue(translator.calls.isEmpty());

        var normal = f.process(observed(f, "s", "e-normal", "normal", 1, "I need healing potions.", "party"));
        assertEquals("ready", normal.payload().path("status").asText());
        assertTrue(translator.last().context().isEmpty(), "Blank facts must not enter subsequent observed context");
        var draft = f.process(f.draft("d-after-blank", "我带治疗药水过来。", null, new ExplicitTarget("normal", null)));
        assertEquals("ready", draft.payload().path("status").asText());
        assertEquals(List.of("normal"), ids(translator.last()));
        assertEquals(2, translator.calls.size());
        assertTrue(translator.calls.stream().flatMap(call -> call.context().stream())
                .noneMatch(message -> message.rawText().isBlank()));
    }

    @Test void explicitlySelectedBlankFactFailsWithoutCallingTranslator() {
        var translator = new RecordingTranslator();
        var f = fixtures(translator);
        var blank = f.process(observed(f, "s", "e-blank", "blank", 1, " \t ", "party"));
        assertEquals("failed", blank.payload().path("status").asText());
        var draft = f.process(f.draft("d-select-blank", "我马上到。", null, new ExplicitTarget("blank", "en")));
        assertEquals("failed", draft.payload().path("status").asText());
        assertTrue(draft.payload().path("translated_text").isNull());
        assertTrue(translator.calls.isEmpty());
    }

    @Test void oversizedHintsAreOmittedOnlyInternallyAndChannelsRemainIsolated() {
        var translator = new RecordingTranslator();
        var f = fixtures(translator);
        String author = "A".repeat(300);
        String channel = "party-" + "x".repeat(300);
        String otherChannel = channel + "-other";
        String original = "I need healing potions.";
        var first = f.event("chat.observed", "e-long-hints", "s", null,
                new ChatObserved("long-hints", 1, original, author, channel, "fixture", TestFixtures.TIME, null, null));
        assertEquals("ready", f.process(first).payload().path("status").asText());
        f.process(observed(f, "s", "e-other-channel", "other-channel", 1, "Unrelated channel text.", otherChannel));
        assertTrue(translator.last().context().isEmpty());
        var normal = f.event("chat.observed", "e-normal-hints", "s", null,
                new ChatObserved("normal", 1, "Please bring them here.", author, channel, "fixture", TestFixtures.TIME, null, null));
        assertEquals("ready", f.process(normal).payload().path("status").asText());
        assertEquals(List.of("long-hints"), ids(translator.last()));
        assertNull(translator.last().context().getFirst().authorHint());
        assertNull(translator.last().context().getFirst().channelHint());

        var draft = f.process(f.draft("d-long-hints", "我带两瓶药水来。", null, new ExplicitTarget("normal", "en")));
        assertEquals("ready", draft.payload().path("status").asText());
        assertEquals(List.of("long-hints", "normal"), ids(translator.last()));
        assertTrue(translator.last().context().stream().allMatch(m -> m.authorHint() == null && m.channelHint() == null));
        assertEquals(author, draft.payload().path("target").path("author_hint").asText());
        var stored = f.repository.snapshot("s", null, 50, 30000).messages().stream()
                .filter(m -> m.observed().messageId().equals("long-hints")).findFirst().orElseThrow().observed();
        assertEquals(author, stored.authorHint());
        assertEquals(channel, stored.channelHint());
        assertEquals(original, stored.rawText());
    }

    @Test void unusableContextIdsDoNotPoisonNormalMessagesAndCannotBeSelectedForTranslation() {
        var translator = new RecordingTranslator();
        var f = fixtures(translator);
        List<String> unusableIds = List.of("x".repeat(257));
        for (int i = 0; i < unusableIds.size(); i++) {
            var response = f.process(observed(f, "s", "e-id-" + i, unusableIds.get(i), 1, "I need healing potions.", "party"));
            assertEquals("ready", response.payload().path("status").asText());
        }
        assertEquals("ready", f.process(observed(f, "s", "e-normal", "normal", 1, "Bring the medicine here.", "party"))
                .payload().path("status").asText());
        assertTrue(translator.last().context().isEmpty());
        assertEquals("ready", f.process(f.draft("d-normal", "我马上到。", null, new ExplicitTarget("normal", "en")))
                .payload().path("status").asText());
        assertEquals(List.of("normal"), ids(translator.last()));
        int before = translator.calls.size();
        for (int i = 0; i < unusableIds.size(); i++) {
            var response = f.process(f.draft("d-invalid-id-" + i, "我马上到。", null, new ExplicitTarget(unusableIds.get(i), "en")));
            assertEquals("failed", response.payload().path("status").asText());
            assertTrue(response.payload().path("translated_text").isNull());
        }
        assertEquals(before, translator.calls.size());
        assertEquals(2, f.repository.snapshot("s", null, 50, 30000).messages().size(), "Original v1 facts stay intact");
    }

    @Test void emptyGlossarySendsNoTermsAndNoneVersionForObservedAndDraftTranslations() {
        var translator = new RecordingTranslator();
        var f = fixtures(translator);
        var workflow = new Workflow(f.codec, f.repository, translator, "zh-CN", 50, 30000,
                (text, context) -> { throw new AssertionError("Explicit choice bypasses resolution"); }, GameGlossary.empty());
        var observed = workflow.process(observed(f, "s", "e-no-glossary", "m1", 1, "I need healing potions.", "party")).orElseThrow();
        assertEquals("ready", f.codec.read(f.codec.write(observed)).payload().path("status").asText());
        var draft = workflow.process(f.draft("d-no-glossary", "我带治疗药水来。", null, new ExplicitTarget("m1", "en"))).orElseThrow();
        assertEquals("ready", f.codec.read(f.codec.write(draft)).payload().path("status").asText());
        assertEquals(2, translator.calls.size());
        assertTrue(translator.calls.stream().allMatch(call -> call.terms().isEmpty() && call.glossaryVersion().equals("none")));
    }
}
