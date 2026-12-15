package com.mixtranslation.agent.input;

import com.mixtranslation.agent.protocol.Events.ChatObserved;
import java.text.Normalizer;
import java.util.ArrayList;
import java.util.List;
import java.util.Objects;

/** Deterministic preparation of OCR text. The caller retains the original observed fact. */
public final class OcrInputProcessor {
    public static final String VERSION = "1.0";

    /** Rule order is stable: unicode_nfc, line_endings_lf, fullwidth_ascii, horizontal_whitespace. */
    public PreparedInput prepare(ChatObserved observed) {
        Objects.requireNonNull(observed, "observed");
        String original = observed.rawText();
        if (!"ocr".equals(observed.source())) return unchanged(original);
        List<String> warnings = observed.ocrConfidence() != null && observed.ocrConfidence() < 0.5
                ? List.of("low_ocr_confidence") : List.of();
        // Reject before any normalization so unreadable input remains exactly available to the caller.
        if (original == null || containsUnreadableCharacter(original))
            return new PreparedInput(original, List.of(), warnings, "OCR_UNREADABLE_TEXT");

        List<String> rules = new ArrayList<>();
        String text = Normalizer.normalize(original, Normalizer.Form.NFC);
        if (!text.equals(original)) rules.add("unicode_nfc");
        String next = text.replace("\r\n", "\n").replace('\r', '\n');
        if (!next.equals(text)) rules.add("line_endings_lf");
        text = next;
        next = foldFullwidthAscii(text);
        if (!next.equals(text)) rules.add("fullwidth_ascii");
        text = next;
        next = normalizeHorizontalWhitespace(text);
        if (!next.equals(text)) rules.add("horizontal_whitespace");
        // Width folding can make a new canonical composition possible (fullwidth e + acute).
        String normalized = Normalizer.normalize(next, Normalizer.Form.NFC);
        if (!normalized.equals(next) && !rules.contains("unicode_nfc")) rules.addFirst("unicode_nfc");
        String error = normalized.codePoints().allMatch(OcrInputProcessor::isWhitespace)
                ? "OCR_EMPTY_TEXT" : null;
        return new PreparedInput(normalized, rules, warnings, error);
    }

    public static PreparedInput unchanged(String text) { return PreparedInput.unchanged(text); }

    /** Apply the same presentation-only normalization to both sides of an echo comparison. */
    public static String comparisonText(String text) {
        String normalized = Normalizer.normalize(text, Normalizer.Form.NFC);
        normalized = normalizeHorizontalWhitespace(foldFullwidthAscii(normalized));
        return Normalizer.normalize(normalized, Normalizer.Form.NFC).strip();
    }

    public record PreparedInput(String text, List<String> appliedRules, List<String> warnings, String errorCode) {
        public PreparedInput {
            appliedRules = List.copyOf(appliedRules);
            warnings = List.copyOf(warnings);
        }
        public boolean usable() { return errorCode == null; }
        public static PreparedInput unchanged(String text) {
            return new PreparedInput(text, List.of(), List.of(), null);
        }
    }

    private static boolean containsUnreadableCharacter(String text) {
        for (int index = 0; index < text.length(); index++) {
            char character = text.charAt(index);
            if (character == '\uFFFD' || (character < 0x20 && character != '\t' && character != '\r' && character != '\n'))
                return true;
            if (Character.isHighSurrogate(character)) {
                if (index + 1 >= text.length() || !Character.isLowSurrogate(text.charAt(index + 1))) return true;
                index++;
            } else if (Character.isLowSurrogate(character)) return true;
        }
        return false;
    }

    private static String foldFullwidthAscii(String text) {
        StringBuilder result = new StringBuilder(text.length());
        for (int index = 0; index < text.length(); index++) {
            char character = text.charAt(index);
            result.append(character >= '\uFF01' && character <= '\uFF5E' ? (char) (character - 0xFEE0) : character);
        }
        return result.toString();
    }

    private static String normalizeHorizontalWhitespace(String text) {
        StringBuilder result = new StringBuilder(text.length());
        boolean pendingSpace = false;
        boolean lineHasContent = false;
        for (int index = 0; index < text.length();) {
            int codePoint = text.codePointAt(index);
            index += Character.charCount(codePoint);
            if (codePoint == '\n' || codePoint == 0x85 || codePoint == 0x2028 || codePoint == 0x2029) {
                // Retain existing Unicode line separators rather than flattening lines into spaces.
                result.appendCodePoint(codePoint);
                pendingSpace = false;
                lineHasContent = false;
            } else if (codePoint == '\t' || Character.getType(codePoint) == Character.SPACE_SEPARATOR) {
                pendingSpace = true;
            } else {
                if (pendingSpace && lineHasContent) result.append(' ');
                result.appendCodePoint(codePoint);
                pendingSpace = false;
                lineHasContent = true;
            }
        }
        return result.toString();
    }

    private static boolean isWhitespace(int codePoint) {
        return Character.isWhitespace(codePoint) || Character.isSpaceChar(codePoint) || codePoint == 0x85;
    }
}
