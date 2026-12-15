package com.mixtranslation.agent.model;

import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.atomic.AtomicReference;
import java.util.stream.IntStream;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class TranslationRequestTest {
    private static TranslationRequest.ContextMessage message(String id, String text) {
        return new TranslationRequest.ContextMessage(id, 1, text, "A", null, "en");
    }
    private static TranslationRequest.Term term(String id) {
        return new TranslationRequest.Term(id, "en", List.of("healing potion"), "恢复药水");
    }
    private static TranslationRequest request(List<TranslationRequest.ContextMessage> context, List<TranslationRequest.Term> terms) {
        return new TranslationRequest("I need two healing potions.", "zh-CN", "en", "draft", 7,
            context.isEmpty() ? null : context.getFirst().messageId(), context, "game-v1", terms);
    }

    @Test void snapshotsContextTermsAndNestedSourceForms() {
        List<String> forms = new ArrayList<>(List.of("healing potion", "healing potions"));
        var term = new TranslationRequest.Term("healing-potion", "en", forms, "恢复药水");
        List<TranslationRequest.ContextMessage> context = new ArrayList<>(List.of(message("m1", "Which potion?")));
        List<TranslationRequest.Term> terms = new ArrayList<>(List.of(term));
        var request = request(context, terms);
        forms.clear(); context.clear(); terms.clear();
        assertEquals(1, request.context().size());
        assertEquals(1, request.terms().size());
        assertEquals(List.of("healing potion", "healing potions"), request.terms().getFirst().sourceForms());
        assertThrows(UnsupportedOperationException.class, () -> request.context().clear());
        assertThrows(UnsupportedOperationException.class, () -> request.terms().clear());
        assertThrows(UnsupportedOperationException.class, () -> request.terms().getFirst().sourceForms().clear());
    }

    @Test void defaultInterfaceOverloadPreservesLegacyLambdasAndRawText() {
        AtomicReference<String> seen = new AtomicReference<>();
        TranslationModel legacy = (text, target) -> { seen.set(text); return new TranslationModel.Translation(target, "en"); };
        String original = "  Hello!\r\nNext line\n";
        var request = TranslationRequest.simple(original, "ja");
        assertEquals("ja", legacy.translate(request).text());
        assertEquals(original, seen.get());
        assertEquals("und", request.sourceLanguageHint());
        assertEquals("standalone", request.mode());
        assertEquals("none", request.glossaryVersion());
        assertNull(request.replyToMessageId());
    }

    @Test void boundsContextCountAndTotalRawCharacters() {
        var eight = IntStream.range(0, 8).mapToObj(i -> message("m" + i, "x".repeat(750))).toList();
        assertDoesNotThrow(() -> request(eight, List.of()));
        var nine = IntStream.range(0, 9).mapToObj(i -> message("m" + i, "text")).toList();
        assertThrows(IllegalArgumentException.class, () -> request(nine, List.of()));
        assertThrows(IllegalArgumentException.class, () -> request(List.of(message("m1", "x".repeat(3001)), message("m2", "x".repeat(3000))), List.of()));
    }

    @Test void selectedMessageMustExistInTheImmutableContextWithoutDuplicateIds() {
        assertThrows(IllegalArgumentException.class, () -> new TranslationRequest("Hello", "ja", "en", "draft", 1,
            "future-id", List.of(message("m1", "Hello")), "none", List.of()));
        assertThrows(IllegalArgumentException.class, () -> request(List.of(message("m1", "First"), message("m1", "Correction")), List.of()));
    }

    @Test void normalizedCopiesCountTowardTheSameContextBudgetAndAbsentCopiesAreOmitted() {
        var boundary = new TranslationRequest.ContextMessage("m", 1, "Ａ".repeat(3000), null, null, "en", "A".repeat(3000));
        assertDoesNotThrow(() -> request(List.of(boundary), List.of()));
        var oversized = new TranslationRequest.ContextMessage("m", 1, "Ａ".repeat(3001), null, null, "en", "A".repeat(3000));
        assertThrows(IllegalArgumentException.class, () -> request(List.of(oversized), List.of()));
        var codec = new com.mixtranslation.agent.protocol.ProtocolCodec();
        assertFalse(codec.tree(message("plain", "Hello")).has("normalized_text"));
        assertEquals("A".repeat(3000), codec.tree(boundary).path("normalized_text").asText());
    }

    @Test void boundsTermCountFormsAndOutputSpelling() {
        var twelve = IntStream.range(0, 12).mapToObj(i -> term("t" + i)).toList();
        assertDoesNotThrow(() -> request(List.of(), twelve));
        var thirteen = IntStream.range(0, 13).mapToObj(i -> term("t" + i)).toList();
        assertThrows(IllegalArgumentException.class, () -> request(List.of(), thirteen));
        assertThrows(IllegalArgumentException.class, () -> new TranslationRequest.Term("t", "en", List.of(), "词"));
        assertThrows(IllegalArgumentException.class, () -> new TranslationRequest.Term("t", "en", List.of("x".repeat(257)), "词"));
        assertThrows(IllegalArgumentException.class, () -> new TranslationRequest.Term("t", "en", List.of("word"), "词".repeat(513)));
    }

    @Test void rejectsInvalidLanguageModeVersionRevisionAndNullCollections() {
        assertThrows(IllegalArgumentException.class, () -> TranslationRequest.simple("Hello", "und"));
        assertThrows(IllegalArgumentException.class, () -> TranslationRequest.simple("Hello", "en_US"));
        assertThrows(IllegalArgumentException.class, () -> new TranslationRequest("Hello", "en", "English language", "observed", 1, null, List.of(), "none", List.of()));
        assertThrows(IllegalArgumentException.class, () -> new TranslationRequest("Hello", "en", "und", "send", 1, null, List.of(), "none", List.of()));
        assertThrows(IllegalArgumentException.class, () -> new TranslationRequest("Hello", "en", "und", "observed", -1, null, List.of(), "none", List.of()));
        assertThrows(IllegalArgumentException.class, () -> new TranslationRequest.ContextMessage("m", 0, "Hello", null, null, "en"));
        assertThrows(IllegalArgumentException.class, () -> new TranslationRequest("Hello", "en", "und", "observed", 1, null, null, "none", List.of()));
        assertThrows(IllegalArgumentException.class, () -> new TranslationRequest.Term("t", "en", java.util.Arrays.asList("word", null), "词"));
    }
}
