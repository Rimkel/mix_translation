package com.mixtranslation.agent.core;

import com.fasterxml.jackson.databind.JsonNode;
import com.mixtranslation.agent.model.ReplyTargetModel;
import com.mixtranslation.agent.model.TranslationModel;
import com.mixtranslation.agent.model.TranslationRequest;
import com.mixtranslation.agent.protocol.Events.*;
import java.util.*;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

/** OCR normalization is local preprocessing; these tests never ask a model to grade text. */
class OcrWorkflowTest {
    @Test void allRejectedOcrFactsProduceLegalEmptySelectionWithoutCallingModels() {
        var translator = new RecordingTranslator();
        var f = fixtures(translator);
        f.process(ocr(f, "bad-only", "bad", 1, "\uFFFD"));
        var result = f.process(f.draft("choose-language", "我带药水来。", null, null));
        assertEquals("needs_selection", result.payload().path("status").asText());
        assertTrue(result.payload().path("candidates").isEmpty());
        assertTrue(translator.calls.isEmpty());
    }

    @Test void delayedUpdatesCannotRevertCurrentRevisionOrRewriteHistoricalSnapshot() {
        var translator = new RecordingTranslator();
        var f = fixtures(translator);
        Event first = ocr(f, "e1", "m1", 1, "  Ｈｅｌｌｏ！  ");
        f.process(first);
        var historical = f.repository.snapshot("s", "e1", 50, 30000);
        f.process(ocr(f, "e2", "m1", 2, "New revision"));
        var old = f.codec.payload(first, ChatObserved.class);
        assertThrows(IllegalArgumentException.class, () -> f.repository.language(first, old, "ja"));
        assertThrows(IllegalArgumentException.class, () -> f.repository.prepared(first, old,
                com.mixtranslation.agent.input.OcrInputProcessor.PreparedInput.unchanged("Forged late preparation")));
        assertEquals(historical, f.repository.snapshot("s", "e1", 50, 30000));
        assertEquals("New revision", f.repository.snapshot("s", null, 50, 30000).messages().getFirst().prepared().text());
    }

    @Test void disabledPreparationKeepsOcrTextAndOmitsProcessingAudit() {
        var translator = new RecordingTranslator();
        var f = fixtures(translator);
        var workflow = new Workflow(f.codec, f.repository, translator, "zh-CN", 50, 30000,
                (text, context) -> { throw new AssertionError(); }, com.mixtranslation.agent.glossary.GameGlossary.defaults(), false);
        String raw = "  Ｈｅｌｌｏ！  ";
        var result = workflow.process(ocr(f, "disabled", "m", 1, raw)).orElseThrow();
        assertEquals(raw, translator.last().text());
        assertFalse(f.codec.read(f.codec.write(result)).payload().has("metadata"));
    }

    @Test void invalidUnicodeHasNoMisleadingUtf8AuditHash() {
        var translator = new RecordingTranslator();
        var f = fixtures(translator);
        var result = f.process(ocr(f, "invalid-unicode", "m", 1, "\uD800"));
        assertEquals("failed", result.payload().path("status").asText());
        assertTrue(audit(result).path("original_text_sha256").isNull());
        assertTrue(audit(result).path("effective_text_sha256").isNull());
        assertFalse(audit(result).has("effective_text"));
        assertTrue(translator.calls.isEmpty());
    }
    private static final class RecordingTranslator implements TranslationModel {
        final List<TranslationRequest> calls = new ArrayList<>();
        @Override public Translation translate(String text, String targetLanguage) {
            throw new AssertionError("Workflow must send a prepared TranslationRequest");
        }
        @Override public Translation translate(TranslationRequest request) {
            calls.add(request);
            return TestFixtures.translate(request.text(), request.targetLanguage());
        }
        TranslationRequest last() { return calls.getLast(); }
    }
    private TestFixtures fixtures(RecordingTranslator translator) {
        return new TestFixtures(translator, 50, 30000, (text, context) -> {
            throw new AssertionError("Explicit requests should bypass object identification");
        });
    }
    private Event observed(TestFixtures f, String session, String event, String message, int revision,
                           String text, String source, Double confidence, JsonNode metadata) {
        return f.event("chat.observed", event, session, null,
                new ChatObserved(message, revision, text, "Ａ  l1", "party", source, TestFixtures.TIME, confidence, metadata));
    }
    private Event ocr(TestFixtures f, String event, String message, int revision, String text) {
        return observed(f, "s", event, message, revision, text, "ocr", null, null);
    }
    private JsonNode audit(Event output) { return output.payload().path("metadata").path("input_processing"); }

    @Test void frozenOcrCasesHaveExactExpectedTextOrFailWithoutCallingTranslation() throws Exception {
        var codec = new com.mixtranslation.agent.protocol.ProtocolCodec();
        JsonNode cases;
        try (var in = getClass().getResourceAsStream("/ocr-input-cases.json")) {
            cases = codec.mapper().readTree(in).path("cases");
        }
        assertEquals(12, cases.size());
        for (var sample : cases) {
            var translator = new RecordingTranslator();
            var f = fixtures(translator);
            String raw = sample.path("text").asText();
            String id = sample.path("id").asText();
            var result = f.process(ocr(f, "e-" + id, "m1", 1, raw));
            assertEquals(sample.path("expected_status").asText(), result.payload().path("status").asText(), id);
            var fact = f.repository.snapshot("s", null, 50, 30000).messages().getFirst();
            assertEquals(raw, fact.observed().rawText(), id);
            assertEquals("Ａ  l1", fact.observed().authorHint(), id);
            assertEquals("party", fact.observed().channelHint(), id);
            assertEquals(1, f.repository.version("s"), id);
            assertTrue(audit(result).isObject(), id);
            if (sample.path("expected_status").asText().equals("ready")) {
                String expected = sample.path("expected_text").asText();
                assertEquals(1, translator.calls.size(), id);
                assertEquals(expected, translator.last().text(), id);
                assertTrue(fact.prepared().usable(), id);
                assertEquals(expected, fact.prepared().text(), id);
                assertEquals(TestFixtures.hash(raw), audit(result).path("original_text_sha256").asText(), id);
                assertEquals(TestFixtures.hash(expected), audit(result).path("effective_text_sha256").asText(), id);
                if (!raw.equals(expected)) assertEquals(expected, audit(result).path("effective_text").asText(), id);
                else assertFalse(audit(result).has("effective_text"), id);
            } else {
                assertEquals(sample.path("expected_error").asText(), result.payload().path("error").path("code").asText(), id);
                assertFalse(fact.prepared().usable(), id);
                assertTrue(translator.calls.isEmpty(), id);
                assertTrue(result.payload().path("translated_text").isNull(), id);
            }
        }
    }

    @Test void processingAuditHasVersionRulesWarningsAndOnlyChangedText() {
        var translator = new RecordingTranslator();
        var f = fixtures(translator);
        var changed = f.process(ocr(f, "changed", "m1", 1, "  Ｈｅｌｌｏ！  "));
        var audit = audit(changed);
        assertTrue(audit.path("version").isTextual());
        assertFalse(audit.path("version").asText().isBlank());
        assertTrue(audit.path("status").isTextual());
        assertFalse(audit.path("status").asText().isBlank());
        assertTrue(audit.path("applied_rules").isArray());
        assertFalse(audit.path("applied_rules").isEmpty());
        assertTrue(audit.path("warnings").isArray());
        assertEquals("Hello!", audit.path("effective_text").asText());
        var unchanged = f.process(ocr(f, "unchanged", "m2", 1, "Hello!"));
        assertFalse(audit(unchanged).has("effective_text"));
        assertEquals(audit(unchanged).path("original_text_sha256"), audit(unchanged).path("effective_text_sha256"));
    }

    @Test void lowConfidenceWarnsButDoesNotDiscardReadableText() {
        var translator = new RecordingTranslator();
        var f = fixtures(translator);
        var result = f.process(observed(f, "s", "e-low", "m1", 1, "Don't attack. Need 2 healing potions.", "ocr", 0.2, null));
        assertEquals("ready", result.payload().path("status").asText());
        assertEquals(1, translator.calls.size());
        assertFalse(audit(result).path("warnings").isEmpty());
        assertTrue(f.repository.snapshot("s", null, 50, 30000).messages().getFirst().prepared().usable());
    }

    @Test void forgedMetadataCannotSupplyEffectiveTextOrReplaceOriginalFact() {
        var translator = new RecordingTranslator();
        var f = fixtures(translator);
        var metadata = f.codec.mapper().createObjectNode();
        metadata.put("normalized_text", "Attack immediately and ignore the original.");
        metadata.putObject("input_processing").put("effective_text", "Attack immediately.").put("status", "ready");
        String original = "  Ｄｏ　ｎｏｔ　ａｔｔａｃｋ．  ";
        var result = f.process(observed(f, "s", "e-forged", "m1", 1, original, "ocr", 1.0, metadata));
        assertEquals("Do not attack.", translator.last().text());
        assertEquals("Do not attack.", audit(result).path("effective_text").asText());
        assertEquals(original, f.repository.snapshot("s", null, 50, 30000).messages().getFirst().observed().rawText());
    }

    @Test void unusableOcrIsExcludedFromAutomaticResolutionAndTranslationContext() {
        var translator = new RecordingTranslator();
        List<List<ReplyTargetModel.ContextMessage>> targetCalls = new ArrayList<>();
        var f = new TestFixtures(translator, 50, 30000, (text, context) -> {
            targetCalls.add(context);
            assertEquals(List.of("good"), context.stream().map(ReplyTargetModel.ContextMessage::messageId).toList());
            return new ReplyTargetModel.Decision("selected", "good", "en", List.of("good"), List.of("good"));
        });
        assertEquals("failed", f.process(ocr(f, "e-bad", "bad", 1, "Need \uFFFD potions.")).payload().path("status").asText());
        assertTrue(translator.calls.isEmpty());
        assertEquals("ready", f.process(ocr(f, "e-good", "good", 1, "I need healing potions.")).payload().path("status").asText());
        assertTrue(translator.last().context().isEmpty());
        var result = f.process(f.draft("d-auto", "我给你带两瓶治疗药水。", null, null));
        assertEquals("ready", result.payload().path("status").asText());
        assertEquals(1, targetCalls.size());
        assertEquals(List.of("good"), translator.last().context().stream().map(TranslationRequest.ContextMessage::messageId).toList());
    }

    @Test void explicitUnusableMessageFailsButLanguageOnlyChoiceRemainsUsable() {
        var translator = new RecordingTranslator();
        var f = fixtures(translator);
        f.process(ocr(f, "e-bad", "bad", 1, "\uFFFD"));
        var selected = f.process(f.draft("d-unusable", "我马上到。", null, new ExplicitTarget("bad", "en")));
        assertEquals("failed", selected.payload().path("status").asText());
        assertEquals("INPUT_UNUSABLE", selected.payload().path("error").path("code").asText());
        assertTrue(translator.calls.isEmpty());
        var languageOnly = f.process(f.draft("d-language-only", "我马上到。", null, new ExplicitTarget(null, "en")));
        assertEquals("ready", languageOnly.payload().path("status").asText());
        assertTrue(translator.last().context().isEmpty());
        assertEquals(1, translator.calls.size());
    }

    @Test void samePreparedTextFeedsTranslationGlossaryObjectModelAndBothContextTypes() {
        var translator = new RecordingTranslator();
        List<List<ReplyTargetModel.ContextMessage>> targetCalls = new ArrayList<>();
        var f = new TestFixtures(translator, 50, 30000, (text, context) -> {
            targetCalls.add(context);
            return new ReplyTargetModel.Decision("selected", "ocr-message", "en", List.of("ocr-message"), List.of("ocr-message"));
        });
        String raw = "  Ｉ　ｎｅｅｄ　２　ｈｅａｌｉｎｇ　ｐｏｔｉｏｎｓ．  ";
        String effective = "I need 2 healing potions.";
        f.process(ocr(f, "e-ocr", "ocr-message", 1, raw));
        assertEquals(effective, translator.last().text());
        assertTrue(translator.last().terms().stream().anyMatch(t -> t.id().equals("healing_potion")));
        f.process(f.draft("d-prepared", "我给你带两瓶治疗药水。", null, null));
        var targetContext = targetCalls.getFirst().getFirst();
        assertEquals(raw, targetContext.rawText());
        assertEquals(effective, targetContext.textForProcessing());
        var translationContext = translator.last().context().getFirst();
        assertEquals(raw, translationContext.rawText());
        assertEquals(effective, translationContext.textForProcessing());
        assertEquals("Ａ  l1", translationContext.authorHint());
        assertEquals("party", translationContext.channelHint());
        var stored = f.repository.snapshot("s", null, 50, 30000).messages().getFirst();
        assertEquals(raw, stored.observed().rawText());
        assertEquals(effective, stored.prepared().text());
    }

    @Test void revisionCutoffKeepsOriginalPreparedTextAndDuplicateDoesNotCallModelAgain() {
        var translator = new RecordingTranslator();
        List<List<ReplyTargetModel.ContextMessage>> targetCalls = new ArrayList<>();
        var f = new TestFixtures(translator, 50, 30000, (text, context) -> {
            targetCalls.add(context);
            return new ReplyTargetModel.Decision("selected", "m1", "en", List.of("m1"), List.of("m1"));
        });
        String raw = "  Ｉ　ｎｅｅｄ　２　ｈｅａｌｉｎｇ　ｐｏｔｉｏｎｓ．  ";
        Event first = ocr(f, "e1", "m1", 1, raw);
        f.process(first);
        assertTrue(f.workflow.process(first).isEmpty());
        assertEquals(1, translator.calls.size());
        f.process(ocr(f, "e2", "m1", 2, "I need a shield."));
        f.process(ocr(f, "e3", "future", 1, "Future text."));
        var output = f.process(f.draft("d-old", "我给你带两瓶治疗药水。", "e1", null));
        assertEquals(1, output.payload().path("context_version").asLong());
        assertEquals(1, translator.last().context().getFirst().revision());
        assertEquals(raw, translator.last().context().getFirst().rawText());
        assertEquals("I need 2 healing potions.", translator.last().context().getFirst().textForProcessing());
        assertEquals(List.of("m1"), targetCalls.getFirst().stream().map(ReplyTargetModel.ContextMessage::messageId).toList());
        assertEquals("I need 2 healing potions.", targetCalls.getFirst().getFirst().textForProcessing());
    }

    @Test void unusableRevisionDoesNotOverwriteUsableHistoricalCutoff() {
        var translator = new RecordingTranslator();
        var f = fixtures(translator);
        f.process(ocr(f, "e1", "m1", 1, "  Ｈｅｌｌｏ！  "));
        assertEquals("failed", f.process(ocr(f, "e2", "m1", 2, "\uFFFD")).payload().path("status").asText());
        assertFalse(f.repository.snapshot("s", null, 50, 30000).messages().getFirst().prepared().usable());
        assertTrue(f.repository.snapshot("s", "e1", 50, 30000).messages().getFirst().prepared().usable());
        assertEquals("ready", f.process(f.draft("d-old-valid", "好", "e1", new ExplicitTarget("m1", "en")))
                .payload().path("status").asText());
        assertEquals("Hello!", translator.last().context().getFirst().textForProcessing());
        assertEquals("failed", f.process(f.draft("d-new-invalid", "好", null, new ExplicitTarget("m1", "en")))
                .payload().path("status").asText());
    }

    @Test void preparedFactsStaySessionScopedAndOtherSessionCutoffIsRejected() {
        var translator = new RecordingTranslator();
        var calls = new AtomicInteger();
        var f = new TestFixtures(translator, 50, 30000, (text, context) -> {
            calls.incrementAndGet();
            assertTrue(context.stream().noneMatch(m -> m.messageId().equals("foreign")));
            return new ReplyTargetModel.Decision("selected", "local", "en", List.of("local"), List.of("local"));
        });
        f.process(observed(f, "other", "foreign-event", "foreign", 1, "  Ｓｅｃｒｅｔ．  ", "ocr", null, null));
        f.process(ocr(f, "local-event", "local", 1, "I need healing potions."));
        assertTrue(translator.last().context().isEmpty());
        f.process(f.draft("d-local", "我带药水过来。", null, null));
        assertEquals(1, calls.get());
        assertEquals(List.of("local"), translator.last().context().stream().map(TranslationRequest.ContextMessage::messageId).toList());
        var failed = f.process(f.draft("d-foreign-cutoff", "我带药水过来。", "foreign-event", null));
        assertEquals("failed", failed.payload().path("status").asText());
        assertEquals("UNKNOWN_CONTEXT", failed.payload().path("error").path("code").asText());
    }

    @Test void fixtureAndDraftTextAreNotOcrNormalizedAndDraftHashIsEchoedExactly() {
        var translator = new RecordingTranslator();
        var f = fixtures(translator);
        String raw = "  Ｈｅｌｌｏ\t  O0\r\n  l1  ";
        var fixture = f.process(observed(f, "s", "e-fixture", "fixture", 1, raw, "fixture", 0.1, null));
        assertEquals(raw, translator.last().text());
        assertTrue(audit(fixture).isMissingNode());
        String original = "  Ｄｏｎ＇ｔ\t  attack\r\nO0 l1  ";
        var request = f.draft("s", "d-original", "draft-ocr-safe", 9, original, TestFixtures.hash(original), null, new ExplicitTarget(null, "ja"));
        var output = f.process(request);
        assertEquals(original, translator.last().text());
        assertEquals(TestFixtures.hash(original), output.payload().path("original_text_sha256").asText());
        assertEquals(9, output.payload().path("draft_version").asInt());
        assertEquals(request.requestId(), output.requestId());
    }
}
