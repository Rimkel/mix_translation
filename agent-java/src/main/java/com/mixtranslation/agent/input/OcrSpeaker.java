package com.mixtranslation.agent.input;

import com.mixtranslation.agent.protocol.Events.ChatObserved;
import java.util.Set;
import java.util.regex.Pattern;

/** Derive display hints without rewriting observed text or trusting names as identities. */
public record OcrSpeaker(String name, String body) {
    private static final Pattern PREFIX = Pattern.compile(
            "^([\\p{L}\\p{N}_][\\p{L}\\p{M}\\p{N}_.#-]{0,31})\\h*[:：](?![:/／])\\h*(?=\\S)");
    private static final Set<String> AMBIGUOUS = Set.of("Me", "You", "本人", "自己");

    public static OcrSpeaker read(ChatObserved observation, String text) {
        if (!"ocr".equals(observation.source())) return new OcrSpeaker(observation.authorHint(), text);
        return parse(observation.authorHint(), text);
    }

    public static OcrSpeaker parse(String supplied, String text) {
        var prefix = PREFIX.matcher(text);
        if (prefix.find() && prefix.group(1).codePoints().anyMatch(Character::isLetter)) {
            String name = prefix.group(1);
            if (supplied == null || supplied.isBlank() || supplied.equals(name))
                return new OcrSpeaker(name, text.substring(prefix.end()));
        }
        return new OcrSpeaker(supplied, text);
    }

    public boolean requiresEchoMatch() {
        return name != null && AMBIGUOUS.contains(name);
    }
}
