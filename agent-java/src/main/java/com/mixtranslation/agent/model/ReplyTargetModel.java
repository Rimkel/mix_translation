package com.mixtranslation.agent.model;

import java.util.List;

public interface ReplyTargetModel {
    Decision identify(String draftText, List<ContextMessage> context);
    record ContextMessage(String messageId, String rawText, String authorHint, String channelHint, String language,
            @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL) String normalizedText) {
        public ContextMessage(String messageId, String rawText, String authorHint, String channelHint, String language) {
            this(messageId, rawText, authorHint, channelHint, language, null);
        }
        public String textForProcessing() { return normalizedText == null ? rawText : normalizedText; }
    }
    record Decision(String status, String messageId, String language, List<String> evidenceMessageIds,
                    List<String> candidateMessageIds) {}
}
