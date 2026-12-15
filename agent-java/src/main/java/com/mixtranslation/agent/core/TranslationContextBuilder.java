package com.mixtranslation.agent.core;

import com.mixtranslation.agent.model.TranslationRequest;
import com.mixtranslation.agent.model.TranslationRequest.ContextMessage;
import com.mixtranslation.agent.protocol.Events.ChatObserved;
import java.util.*;

/** Selects complete facts from one immutable snapshot, never from current repository state. */
final class TranslationContextBuilder {
    private TranslationContextBuilder() {}

    static List<ContextMessage> observed(SessionRepository.Snapshot prior, ChatObserved current) {
        var selected = new LinkedHashSet<String>();
        int characters = 0;
        var messages = prior.messages();
        for (int i = messages.size() - 1; i >= 0; i--) {
            var message = messages.get(i);
            var fact = message.observed();
            if (fact.messageId().equals(current.messageId()) || !Objects.equals(fact.channelHint(), current.channelHint())) continue;
            if (fits(selected, characters, message)) {
                selected.add(fact.messageId());
                characters += characters(message);
            }
        }
        return ordered(messages, selected);
    }

    static List<ContextMessage> draft(SessionRepository.Snapshot snapshot, String targetId, List<String> evidence) {
        // A language-only choice does not authorize guessing a recipient from nearby chat.
        if (targetId == null) return List.of();
        var messages = snapshot.messages();
        int targetIndex = -1;
        for (int i = 0; i < messages.size(); i++) {
            if (messages.get(i).observed().messageId().equals(targetId)) { targetIndex = i; break; }
        }
        if (targetIndex < 0) throw new IllegalArgumentException("Selected message is outside the fixed snapshot");
        var target = messages.get(targetIndex).observed();
        if (!usable(messages.get(targetIndex)))
            throw new IllegalArgumentException("Selected message is blank or exceeds translation context budget");
        var selected = new LinkedHashSet<String>();
        selected.add(targetId);
        int characters = characters(messages.get(targetIndex));
        // Evidence has already passed resolver validation, but still obeys channel and size limits.
        for (var message : messages) {
            var fact = message.observed();
            if (!selected.contains(fact.messageId()) && evidence.contains(fact.messageId())
                    && Objects.equals(fact.channelHint(), target.channelHint()) && fits(selected, characters, message)) {
                selected.add(fact.messageId());
                characters += characters(message);
            }
        }
        for (int i = targetIndex - 1; i >= 0; i--) {
            var fact = messages.get(i).observed();
            if (!selected.contains(fact.messageId()) && Objects.equals(fact.channelHint(), target.channelHint())
                    && fits(selected, characters, messages.get(i))) {
                selected.add(fact.messageId());
                characters += characters(messages.get(i));
            }
        }
        return ordered(messages, selected);
    }

    private static boolean fits(Set<String> selected, int characters, SessionRepository.Message message) {
        return usable(message) && selected.size() < TranslationRequest.MAX_CONTEXT_MESSAGES
                && characters(message) <= TranslationRequest.MAX_CONTEXT_CHARACTERS - characters;
    }
    private static boolean usable(SessionRepository.Message message) {
        var fact = message.observed();
        if (!message.prepared().usable()) return false;
        return !fact.messageId().isBlank() && fact.messageId().length() <= 256
                && !fact.rawText().isBlank() && !message.prepared().text().isBlank()
                && characters(message) <= TranslationRequest.MAX_CONTEXT_CHARACTERS;
    }
    private static int characters(SessionRepository.Message message) {
        String raw = message.observed().rawText(), effective = message.prepared().text();
        return raw.length() + (raw.equals(effective) ? 0 : effective.length());
    }
    private static String boundedHint(String hint) {
        // Keep original facts intact; omit oversized optional hints from the model request.
        return hint == null || hint.length() <= 256 ? hint : null;
    }
    private static List<ContextMessage> ordered(List<SessionRepository.Message> messages, Set<String> ids) {
        return messages.stream().filter(message -> ids.contains(message.observed().messageId())).map(message -> {
            var fact = message.observed();
            return new ContextMessage(fact.messageId(), fact.revision(), fact.rawText(), boundedHint(message.authorHint()),
                    boundedHint(fact.channelHint()), message.language(),
                    fact.rawText().equals(message.prepared().text()) ? null : message.prepared().text());
        }).toList();
    }
}
