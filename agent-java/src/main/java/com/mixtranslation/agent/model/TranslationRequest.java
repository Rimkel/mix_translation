package com.mixtranslation.agent.model;

import com.fasterxml.jackson.databind.PropertyNamingStrategies;
import com.fasterxml.jackson.databind.annotation.JsonNaming;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;

/** Internal immutable translation input; the external v1 protocol is unchanged. */
@JsonNaming(PropertyNamingStrategies.SnakeCaseStrategy.class)
public record TranslationRequest(String text, String targetLanguage, String sourceLanguageHint, String mode,
        long contextVersion, String replyToMessageId, List<ContextMessage> context,
        String glossaryVersion, List<Term> terms) {
    public static final int MAX_CONTEXT_MESSAGES = 8;
    public static final int MAX_CONTEXT_CHARACTERS = 6000;
    public static final int MAX_TERMS = 12;

    public TranslationRequest {
        requireText(text, "text", 100_000);
        requireLanguage(targetLanguage, "targetLanguage", false);
        requireLanguage(sourceLanguageHint, "sourceLanguageHint", true);
        if (mode == null || !Set.of("observed", "draft", "standalone").contains(mode))
            throw new IllegalArgumentException("mode must be observed, draft or standalone");
        if (contextVersion < 0) throw new IllegalArgumentException("contextVersion must be nonnegative");
        context = immutable(context, "context");
        terms = immutable(terms, "terms");
        if (context.size() > MAX_CONTEXT_MESSAGES) throw new IllegalArgumentException("At most 8 context messages are allowed");
        if (context.stream().mapToLong(message -> message.rawText().length()
                + (message.normalizedText() == null ? 0 : message.normalizedText().length())).sum() > MAX_CONTEXT_CHARACTERS)
            throw new IllegalArgumentException("Context raw and normalized text exceeds 6000 characters");
        Set<String> messageIds = new HashSet<>();
        for (ContextMessage message : context) {
            if (!messageIds.add(message.messageId())) throw new IllegalArgumentException("Duplicate context message ID");
        }
        if (replyToMessageId != null && !messageIds.contains(replyToMessageId))
            throw new IllegalArgumentException("Selected reply message must be in the fixed context");
        requireText(glossaryVersion, "glossaryVersion", 128);
        if (terms.size() > MAX_TERMS) throw new IllegalArgumentException("At most 12 terms are allowed");
        Set<String> termIds = new HashSet<>();
        for (Term term : terms) {
            if (!termIds.add(term.id())) throw new IllegalArgumentException("Duplicate glossary term ID");
        }
    }

    public static TranslationRequest simple(String text, String targetLanguage) {
        return new TranslationRequest(text, targetLanguage, "und", "standalone", 0, null, List.of(), "none", List.of());
    }

    @JsonNaming(PropertyNamingStrategies.SnakeCaseStrategy.class)
    public record ContextMessage(String messageId, int revision, String rawText, String authorHint,
                                 String channelHint, String language,
            @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL) String normalizedText) {
        public ContextMessage(String messageId, int revision, String rawText, String authorHint, String channelHint, String language) {
            this(messageId, revision, rawText, authorHint, channelHint, language, null);
        }
        public String textForProcessing() { return normalizedText == null ? rawText : normalizedText; }
        public ContextMessage {
            requireText(messageId, "messageId", 256);
            if (revision < 1) throw new IllegalArgumentException("Context revision must be positive");
            requireText(rawText, "rawText", MAX_CONTEXT_CHARACTERS);
            requireOptionalText(authorHint, "authorHint", 256);
            requireOptionalText(channelHint, "channelHint", 256);
            requireLanguage(language, "context language", true);
            if (normalizedText != null) requireText(normalizedText, "normalizedText", MAX_CONTEXT_CHARACTERS);
        }
    }

    @JsonNaming(PropertyNamingStrategies.SnakeCaseStrategy.class)
    public record Term(String id, String sourceLanguage, List<String> sourceForms, String targetText) {
        public Term {
            requireText(id, "term id", 128);
            requireLanguage(sourceLanguage, "term sourceLanguage", false);
            sourceForms = immutable(sourceForms, "sourceForms");
            if (sourceForms.isEmpty() || sourceForms.size() > 16)
                throw new IllegalArgumentException("A term must have 1 to 16 source forms");
            sourceForms.forEach(form -> requireText(form, "source form", 256));
            if (new HashSet<>(sourceForms).size() != sourceForms.size()) throw new IllegalArgumentException("Duplicate source forms");
            requireText(targetText, "targetText", 512);
        }
    }

    private static void requireText(String value, String field, int maxLength) {
        if (value == null || value.isBlank() || value.length() > maxLength)
            throw new IllegalArgumentException(field + " is blank or exceeds its length limit");
    }
    private static void requireOptionalText(String value, String field, int maxLength) {
        if (value != null && value.length() > maxLength) throw new IllegalArgumentException(field + " exceeds its length limit");
    }
    private static void requireLanguage(String value, String field, boolean allowUnknown) {
        if (value == null || value.isBlank() || value.length() > 64)
            throw new IllegalArgumentException(field + " must be a BCP 47 tag");
        try { new Locale.Builder().setLanguageTag(value).build(); }
        catch (java.util.IllformedLocaleException e) { throw new IllegalArgumentException(field + " must be a BCP 47 tag"); }
        if (!allowUnknown && value.split("-", 2)[0].equalsIgnoreCase("und"))
            throw new IllegalArgumentException(field + " must identify a language");
    }
    private static <T> List<T> immutable(List<T> source, String field) {
        if (source == null || source.stream().anyMatch(java.util.Objects::isNull))
            throw new IllegalArgumentException(field + " must be a nonnull list without null elements");
        return List.copyOf(source);
    }
}
