package com.mixtranslation.agent.core;

import com.mixtranslation.agent.model.MockReplyTargetModel;
import com.mixtranslation.agent.model.ReplyTargetModel;
import com.mixtranslation.agent.protocol.Events.*;
import com.mixtranslation.agent.protocol.ProtocolCodec;
import java.util.*;

/** Policy and validation boundary: model suggestions never directly become protocol targets. */
public final class TargetResolver {
    public record Resolution(Target target, List<Target> candidates, List<String> evidence) {
        public Resolution { candidates = List.copyOf(candidates); evidence = List.copyOf(evidence); }
    }
    private final ReplyTargetModel model;
    public TargetResolver() { this(new MockReplyTargetModel()); }
    public TargetResolver(ReplyTargetModel model) { this.model = Objects.requireNonNull(model); }

    public Resolution resolve(DraftRequested draft, SessionRepository.Snapshot snapshot) {
        Map<String, SessionRepository.Message> allowed = new LinkedHashMap<>();
        snapshot.messages().stream().filter(m -> m.prepared().usable()).forEach(m -> allowed.put(m.observed().messageId(), m));
        var explicit = draft.explicitTarget();
        if (explicit != null && explicit.messageId() != null) {
            var message = allowed.get(explicit.messageId());
            if (message == null) throw new IllegalArgumentException("Explicit target outside snapshot");
            String language = explicit.language() != null ? explicit.language() : message.language();
            Target target = new Target(message.observed().messageId(), message.authorHint(), language);
            return known(language) ? new Resolution(target, List.of(), List.of(explicit.messageId()))
                    : new Resolution(null, List.of(target), List.of(explicit.messageId()));
        }
        if (explicit != null && explicit.language() != null) {
            if (known(explicit.language())) return new Resolution(new Target(null, null, explicit.language()), List.of(), List.of());
            return fallback(allowed);
        }
        if (allowed.isEmpty() || genericReply(draft.originalText()) || allowed.values().stream().noneMatch(m -> known(m.language())))
            return fallback(allowed);

        List<ReplyTargetModel.ContextMessage> context = allowed.values().stream().map(m ->
                new ReplyTargetModel.ContextMessage(m.observed().messageId(), m.observed().rawText(),
                        m.authorHint(), m.observed().channelHint(), m.language(),
                        m.prepared().text().equals(m.observed().rawText()) ? null : m.prepared().text())).toList();
        try {
            var result = model.identify(draft.originalText(), context);
            if (result == null || !validIds(result.evidenceMessageIds(), allowed) || !validIds(result.candidateMessageIds(), allowed))
                return fallback(allowed);
            if ("ambiguous".equals(result.status())) {
                if (result.messageId() != null || result.language() != null) return fallback(allowed);
                if (result.candidateMessageIds().isEmpty()) return fallback(allowed);
                return new Resolution(null, result.candidateMessageIds().stream().map(id -> target(allowed.get(id))).toList(),
                        result.evidenceMessageIds());
            }
            if (!"selected".equals(result.status()) || result.messageId() == null || !allowed.containsKey(result.messageId())
                    || result.candidateMessageIds().size() != 1 || !result.candidateMessageIds().getFirst().equals(result.messageId())
                    || !result.evidenceMessageIds().contains(result.messageId())) return fallback(allowed);
            var selected = allowed.get(result.messageId());
            if (!known(selected.language()) || !known(result.language()) || !selected.language().equalsIgnoreCase(result.language()))
                return fallback(allowed);
            return new Resolution(target(selected), List.of(), result.evidenceMessageIds());
        } catch (Exception ignored) {
            return fallback(allowed);
        }
    }
    private boolean validIds(List<String> ids, Map<String, SessionRepository.Message> allowed) {
        return ids != null && ids.size() <= allowed.size() && new HashSet<>(ids).size() == ids.size()
                && ids.stream().allMatch(id -> id != null && allowed.containsKey(id));
    }
    private Resolution fallback(Map<String, SessionRepository.Message> allowed) {
        // Selectable options are not supporting evidence for an unmade decision.
        return new Resolution(null, allowed.values().stream().map(this::target).toList(), List.of());
    }
    private Target target(SessionRepository.Message m) {
        return new Target(m.observed().messageId(), m.authorHint(), m.language());
    }
    private boolean known(String language) {
        return ProtocolCodec.validLanguage(language) && !language.split("-")[0].equalsIgnoreCase("und");
    }
    private boolean genericReply(String original) {
        if (original == null || original.isBlank()) return true;
        String text = original.toLowerCase(Locale.ROOT).replaceAll("[\\p{P}\\p{Z}\\s]", "");
        return Set.of("好", "好的", "行", "可以", "嗯", "我也是", "也是", "谢谢", "收到", "ok", "okay", "yes", "no", "metoo",
                "thanks", "great", "はい", "いいえ", "私も", "わかった", "了解", "ありがとう").contains(text);
    }
}
