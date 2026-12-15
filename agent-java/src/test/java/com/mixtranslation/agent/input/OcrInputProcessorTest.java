package com.mixtranslation.agent.input;

import com.mixtranslation.agent.protocol.Events.ChatObserved;
import java.util.ArrayList;
import java.util.List;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class OcrInputProcessorTest {
    private final OcrInputProcessor processor = new OcrInputProcessor();

    private static ChatObserved observed(String text, String source, Double confidence) {
        return new ChatObserved("fixture-message", 1, text, "M1rn", "party", source,
                "2026-12-12T12:00:00+08:00", confidence, null);
    }
    private OcrInputProcessor.PreparedInput ocr(String text) { return processor.prepare(observed(text, "ocr", null)); }

    @Test void leavesNormalFourLanguageTextAndMixedTextUnchanged() {
        for (String text : List.of("Don't attack yet. I need 2 healing potions.", "先不要攻击。我需要两瓶药水。",
                "まだ攻撃しないで。ポーションは2個です。", "아직 공격하지 마세요. 물약 2개가 필요해요.",
                "Aさん和M1 need 2 물약 👍")) {
            var prepared = ocr(text);
            assertEquals(text, prepared.text());
            assertTrue(prepared.usable());
            assertTrue(prepared.appliedRules().isEmpty());
            assertTrue(prepared.warnings().isEmpty());
        }
    }

    @Test void appliesOnlyTheSpecifiedNormalizationsInStableOrder() {
        String original = "\u3000Ｃａｆｅ\u0301\t\u00A0Ａ  Ｂ\u2009 \r\n  第二行\r\t第三行\u3000\r";
        var prepared = ocr(original);
        assertEquals("Café A B\n第二行\n第三行\n", prepared.text());
        assertEquals(List.of("unicode_nfc", "line_endings_lf", "fullwidth_ascii", "horizontal_whitespace"), prepared.appliedRules());
        assertTrue(prepared.usable());
    }

    @Test void nfcCombinesCanonicalLatinAndHangulWithoutCompatibilityNormalization() {
        var prepared = ocr("Cafe\u0301 \u1100\u1161 ① Ⅳ ㍿ ﬃ ｶﾞ");
        assertEquals("Café 가 ① Ⅳ ㍿ ﬃ ｶﾞ", prepared.text());
        assertEquals(List.of("unicode_nfc"), prepared.appliedRules());
        assertTrue(prepared.usable());
    }

    @Test void normalizesHorizontalUnicodeSpacesAndTrimsEachLineWithoutLosingLines() {
        String input = " \tfirst\u00A0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200A\u202F\u205F\u3000second \n \t\n third\t ";
        var prepared = ocr(input);
        assertEquals("first second\n\nthird", prepared.text());
        assertEquals(2, prepared.text().chars().filter(c -> c == '\n').count());
        // EN/EM QUAD have canonical equivalents, so NFC also changes this input before spacing.
        assertEquals(List.of("unicode_nfc", "horizontal_whitespace"), prepared.appliedRules());
        assertEquals("first\u2028second\u2029third\u0085fourth", ocr(" first \u2028 second \u2029 third \u0085 fourth ").text());
    }

    @Test void preservesEmojiJoinersVariationSelectorsLongVowelsAndUncomposedJamo() {
        for (String text : List.of("👩🏽‍💻 👨‍👩‍👧‍👦 ❤️ 🏳️‍🌈", "👍", "コーヒーとゲーム", "ㄱ ᄀ ᅡ", "A\u200DB\uFE0F")) {
            var prepared = ocr(text);
            assertEquals(text, prepared.text());
            assertTrue(prepared.usable());
            assertTrue(prepared.appliedRules().isEmpty());
        }
    }

    @Test void doesNotGuessSimilarGlyphsRepairWordsOrChangeNegationNumbersAndNames() {
        String original = "O0 l1 I1 M1 rn m Rimkel 不要攻击 15秒\nheal-\ning potion";
        var prepared = ocr(original);
        assertEquals(original, prepared.text());
        assertTrue(prepared.appliedRules().isEmpty());
        assertEquals("不要攻击 15秒 O0 l1 M1 rn", ocr("不要攻击 １５秒 Ｏ０ ｌ１ Ｍ１ ｒｎ").text());
    }

    @Test void fixtureAndOtherSourcesAreExactPassThroughEvenWhenUnreadableOrLowConfidence() {
        String original = " \tＡ\r\n\uFFFD\u0001";
        for (String source : java.util.Arrays.asList("fixture", "future-source", null)) {
            var prepared = processor.prepare(observed(original, source, 0.1));
            assertEquals(original, prepared.text());
            assertTrue(prepared.usable());
            assertEquals(List.of(), prepared.appliedRules());
            assertEquals(List.of(), prepared.warnings());
        }
    }

    @Test void lowConfidenceIsOnlyAWarningAndBoundaryOrUnknownDoesNotChangeText() {
        var low = processor.prepare(observed("Don't attack", "ocr", 0.49));
        assertEquals("Don't attack", low.text());
        assertTrue(low.usable());
        assertEquals(List.of("low_ocr_confidence"), low.warnings());
        for (Double confidence : java.util.Arrays.asList(null, 0.5, 0.9)) {
            var prepared = processor.prepare(observed("Don't attack", "ocr", confidence));
            assertTrue(prepared.usable());
            assertTrue(prepared.warnings().isEmpty());
        }
    }

    @Test void rejectsReplacementCharacterEveryForbiddenC0AndUnpairedSurrogatesBeforeChangingRawText() {
        List<String> invalid = new ArrayList<>(List.of("\uFFFD", "\uD83D", "\uDC69", "\uD83Dno pair", "bad\uDC69"));
        for (char character = 0; character < 0x20; character++) {
            if (character != '\t' && character != '\r' && character != '\n') invalid.add("a" + character + "b");
        }
        for (String fragment : invalid) {
            String original = " Ａ\r\n" + fragment;
            var prepared = processor.prepare(observed(original, "ocr", 0.1));
            assertEquals(original, prepared.text());
            assertEquals("OCR_UNREADABLE_TEXT", prepared.errorCode());
            assertFalse(prepared.usable());
            assertTrue(prepared.appliedRules().isEmpty());
            assertEquals(List.of("low_ocr_confidence"), prepared.warnings());
        }
    }

    @Test void blankNormalizedTextIsRejectedWhileItsLineStructureIsRetained() {
        for (String original : List.of("", " \t\u3000", "\r\n \t\r\n", "\u2028\u2029", "\u0085")) {
            var prepared = ocr(original);
            assertFalse(prepared.usable());
            assertEquals("OCR_EMPTY_TEXT", prepared.errorCode());
        }
        assertEquals("\n\n", ocr("\r\n \t\r\n").text());
    }

    @Test void resultListsAreDefensiveImmutableCopiesAndUnchangedPreservesExactText() {
        List<String> rules = new ArrayList<>(List.of("unicode_nfc"));
        List<String> warnings = new ArrayList<>(List.of("low_ocr_confidence"));
        var prepared = new OcrInputProcessor.PreparedInput("text", rules, warnings, null);
        rules.clear(); warnings.clear();
        assertEquals(List.of("unicode_nfc"), prepared.appliedRules());
        assertEquals(List.of("low_ocr_confidence"), prepared.warnings());
        assertThrows(UnsupportedOperationException.class, () -> prepared.appliedRules().clear());
        assertThrows(UnsupportedOperationException.class, () -> prepared.warnings().clear());
        String original = "\tＡ\r\n";
        assertEquals(original, OcrInputProcessor.unchanged(original).text());
        assertEquals(original, OcrInputProcessor.PreparedInput.unchanged(original).text());
        assertEquals("1.0", OcrInputProcessor.VERSION);
    }
}
