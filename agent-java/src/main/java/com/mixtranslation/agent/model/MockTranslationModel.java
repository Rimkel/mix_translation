package com.mixtranslation.agent.model;

import com.mixtranslation.agent.input.OcrSpeaker;
import java.util.List;
import java.util.Locale;

/** Deliberately small, hand-authored fixture translator. It is not a general translation service. */
public final class MockTranslationModel implements TranslationModel {
    private record Phrase(String english, String chinese, String japanese, String korean) {
        Phrase(String english, String chinese, String japanese) {
            this(english, chinese, japanese, null);
        }
    }
    private static final List<Phrase> PHRASES = List.of(
        new Phrase("I'm going to eat dinner.", "我要去吃饭。", "ご飯を食べに行きます。"),
        new Phrase("I am going to eat dinner.", "我要去吃晚饭。", "ご飯を食べます。"),
        new Phrase("I'm going to eat lunch.", "我要去吃午饭。", "昼ご飯を食べに行きます。"),
        new Phrase("I'm going to take a shower.", "我要去洗澡。", "シャワーを浴びてきます。"),
        new Phrase("I'm going to take a bath.", "我要去泡澡。", "お風呂に入ってきます。"),
        new Phrase("I'm taking a shower.", "我要洗澡。", "シャワーを浴びます。"),
        new Phrase("I'm going to bed. Good night!", "我要睡了，晚安！", "もう寝ます。おやすみ！"),
        new Phrase("Good night!", "晚安", "おやすみなさい", "잘 자요!"),
        new Phrase("Enjoy your meal!", "吃饭愉快！", "食事を楽しんでね！"),
        new Phrase("Enjoy your shower!", "洗澡愉快！", "シャワーを楽しんでね！"),
        new Phrase("Let's play together after you finish eating.", "吃完饭再一起玩。", "ご飯を食べ終わったら一緒に遊ぼう。", "다 먹고 나서 같이 놀아요."),
        new Phrase("I'll wait for you to finish eating.", "等你吃完饭。", "食べ終わるまで待つよ。"),
        new Phrase("I'll wait for you.", "我等你。", "待ってるよ。"),
        new Phrase("Me too.", "我也是", "私も。"),
        new Phrase("Okay.", "好", "わかった。", "좋아요."),
        new Phrase("Hello!", "你好！", "こんにちは！"),
        new Phrase("Let's attack the boss.", "我们去打首领。", "ボスを攻撃しよう。"),
        new Phrase("I'm going to eat too.", "我也去吃饭。", "私もご飯を食べに行きます。")
    );

    @Override public Translation translate(TranslationRequest request) {
        if ("observed".equals(request.mode())) {
            var speaker = OcrSpeaker.parse(null, request.text());
            if (speaker.name() != null) {
                var result = translate(speaker.body(), request.targetLanguage());
                return new Translation(speaker.name() + ": " + result.text(), result.detectedLanguage());
            }
        }
        return TranslationModel.super.translate(request);
    }

    @Override public Translation translate(String text, String targetLanguage) {
        if (text == null || text.isBlank()) throw new ModelFailure("MODEL_EMPTY_INPUT", "Input text is blank");
        String source = detectLanguage(text);
        String target = base(targetLanguage);
        if (base(source).equals(target) && !target.equals("und")) return new Translation(text, source);
        for (Phrase phrase : PHRASES) {
            if (matches(text, phrase.english) || matches(text, phrase.chinese) || matches(text, phrase.japanese)
                    || phrase.korean != null && matches(text, phrase.korean)) {
                String result = switch (target) {
                    case "en" -> phrase.english;
                    case "zh" -> phrase.chinese;
                    case "ja" -> phrase.japanese;
                    case "ko" -> phrase.korean;
                    default -> null;
                };
                if (result != null) return new Translation(result, source);
            }
        }
        throw new ModelFailure("MOCK_UNSUPPORTED_TEXT", "Text is outside the hand-authored mock dictionary");
    }
    private static boolean matches(String text, String sample) { return normalize(text).equals(normalize(sample)); }
    private static String normalize(String text) { return text.toLowerCase(Locale.ROOT).replaceAll("[\\p{P}\\s]", ""); }
    private static String base(String language) { return language == null ? "und" : Locale.forLanguageTag(language).getLanguage(); }
    public static String detectLanguage(String text) {
        if (text == null) return "und";
        if (text.codePoints().anyMatch(c -> Character.UnicodeScript.of(c) == Character.UnicodeScript.HANGUL)) return "ko";
        if (text.codePoints().anyMatch(c -> c >= 0x3040 && c <= 0x30ff)) return "ja";
        if (text.codePoints().anyMatch(c -> c >= 0x4e00 && c <= 0x9fff)) return "zh-CN";
        if (text.matches("(?s).*[A-Za-z].*")) return "en";
        return "und";
    }
}
