package com.mixtranslation.agent.model;

import com.mixtranslation.agent.input.OcrSpeaker;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import static java.util.Map.entry;

/** Exact hand-authored demo fixture vocabulary only; never reads evaluation labels or scores. */
public final class MockReplyTargetModel implements ReplyTargetModel {
    private static final Map<String, String> DRAFT_TOPICS = normalized(Map.ofEntries(
        entry("吃饭愉快", "meal"), entry("吃完饭再一起玩", "meal"), entry("等你吃完饭", "meal"),
        entry("洗澡愉快", "shower"), entry("Enjoy your meal", "meal"), entry("Enjoy your shower", "shower"),
        entry("晚安", "bedtime")
    ));
    private static final Map<String, String> MESSAGE_TOPICS = normalized(Map.ofEntries(
        entry("I'm going to eat dinner.", "meal"), entry("I am going to eat dinner.", "meal"),
        entry("Time to eat dinner.", "meal"), entry("I'm going to eat lunch.", "meal"),
        entry("ご飯を食べます。", "meal"), entry("ご飯を食べに行きます。", "meal"),
        entry("私もご飯を食べに行きます。", "meal"), entry("我要去吃饭。", "meal"),
        entry("シャワーを浴びてきます。", "shower"), entry("シャワーを浴びます。", "shower"),
        entry("お風呂に入ってきます。", "shower"), entry("I'm going to take a shower.", "shower"),
        entry("我要去洗澡。", "shower"), entry("もう寝ます。おやすみ！", "bedtime"),
        entry("I'm going to bed. Good night!", "bedtime"),
        entry("おやすみなさい", "bedtime"), entry("Good night!", "bedtime")
    ));

    @Override public Decision identify(String draftText, List<ContextMessage> context) {
        String topic = DRAFT_TOPICS.get(normalize(draftText));
        List<ContextMessage> matching = topic == null ? List.of() : context.stream()
            .filter(message -> topic.equals(MESSAGE_TOPICS.get(normalize(
                    OcrSpeaker.parse(message.authorHint(), message.textForProcessing()).body())))).toList();
        if (matching.size() == 1) {
            ContextMessage selected = matching.getFirst();
            if (DeepSeekTranslationModel.validLanguage(selected.language()) && !selected.language().split("-", 2)[0].equalsIgnoreCase("und"))
                return new Decision("selected", selected.messageId(), selected.language(), List.of(selected.messageId()), List.of(selected.messageId()));
        }
        List<String> candidates = (matching.isEmpty() ? context : matching).stream().map(ContextMessage::messageId).distinct().toList();
        return new Decision("ambiguous", null, null, matching.stream().map(ContextMessage::messageId).distinct().toList(), candidates);
    }

    private static Map<String, String> normalized(Map<String, String> source) {
        return source.entrySet().stream().collect(java.util.stream.Collectors.toUnmodifiableMap(e -> normalize(e.getKey()), Map.Entry::getValue));
    }
    private static String normalize(String text) {
        return text == null ? "" : text.toLowerCase(Locale.ROOT).replaceAll("[\\p{P}\\s]", "");
    }
}
