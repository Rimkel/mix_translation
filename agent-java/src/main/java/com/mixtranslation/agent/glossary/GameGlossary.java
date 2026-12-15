package com.mixtranslation.agent.glossary;

import com.fasterxml.jackson.core.JsonParser;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.mixtranslation.agent.model.TranslationRequest;

import java.io.IOException;
import java.io.InputStream;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

/** Immutable, local translation hints; never rewrites source text or executes tools. */
public final class GameGlossary {
    private static final String RESOURCE = "/glossary/game-terms.v1.json";
    private static final int MAX_HINTS = 12;
    private static final Set<String> LANGUAGES = Set.of("zh-CN", "en", "ja", "ko");
    private static final List<String> LANGUAGE_ORDER = List.of("zh-CN", "en", "ja", "ko");
    private static final GameGlossary EMPTY = new GameGlossary("none", List.of());
    private final String version;
    private final List<Concept> concepts;

    private record Form(String text, Pattern pattern) {}
    private record Localized(String canonical, List<Form> forms) {}
    private record Concept(String id, Map<String, Localized> languages) {}

    private GameGlossary(String version, List<Concept> concepts) {
        this.version = version;
        this.concepts = List.copyOf(concepts);
    }

    private static final class DefaultHolder {
        private static final GameGlossary INSTANCE = loadResource();
    }

    /** Loads and validates the resource once, on first use. */
    public static GameGlossary defaults() { return DefaultHolder.INSTANCE; }
    public static GameGlossary empty() { return EMPTY; }
    public String version() { return version; }

    /**
     * Returns hints only for forms actually found in text. Unknown source language
     * permits a search across supported languages; unsupported known tags do not.
     * Regional en/ja/ko tags share the base entry; Chinese is explicitly zh-CN only.
     */
    public List<TranslationRequest.Term> lookup(String text, String sourceLanguageHint, String targetLanguage) {
        if (text == null || text.isBlank() || concepts.isEmpty()) return List.of();
        String target = languageKey(targetLanguage);
        if (target == null) return List.of();
        boolean unknown = sourceLanguageHint == null || sourceLanguageHint.equalsIgnoreCase("und");
        String source = unknown ? null : languageKey(sourceLanguageHint);
        if (!unknown && source == null) return List.of();
        List<String> sources = unknown ? LANGUAGE_ORDER : List.of(source);
        var hints = new ArrayList<TranslationRequest.Term>();
        for (Concept concept : concepts) {
            for (String candidate : sources) {
                Localized localized = concept.languages().get(candidate);
                List<String> matched = localized.forms().stream()
                        .filter(form -> form.pattern().matcher(text).find()).map(Form::text).toList();
                if (!matched.isEmpty()) {
                    hints.add(new TranslationRequest.Term(concept.id(), candidate, matched,
                            concept.languages().get(target).canonical()));
                    break; // A concept yields at most one hint, including mixed-language input.
                }
            }
            if (hints.size() == MAX_HINTS) break;
        }
        return List.copyOf(hints);
    }

    private static String languageKey(String tag) {
        if (tag == null || tag.isBlank()) return null;
        try {
            Locale locale = new Locale.Builder().setLanguageTag(tag).build();
            if (tag.equalsIgnoreCase("zh-CN")) return "zh-CN";
            String base = locale.getLanguage();
            return Set.of("en", "ja", "ko").contains(base) ? base : null;
        } catch (java.util.IllformedLocaleException invalid) {
            return null;
        }
    }

    private static GameGlossary loadResource() {
        try (InputStream stream = GameGlossary.class.getResourceAsStream(RESOURCE)) {
            if (stream == null) throw invalidResource();
            return parse(stream);
        } catch (IOException exception) {
            throw invalidResource();
        }
    }

    // Package visibility permits independent validation tests without a second resource API.
    static GameGlossary parse(InputStream stream) {
        ObjectMapper mapper = new ObjectMapper()
                .enable(JsonParser.Feature.STRICT_DUPLICATE_DETECTION)
                .enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS);
        try {
            JsonNode root = mapper.readTree(stream);
            fields(root, Set.of("version", "terms"));
            String version = string(root.get("version"));
            if (!version.matches("[1-9][0-9]*\\.[0-9]+")) throw invalidResource();
            JsonNode terms = root.get("terms");
            if (!terms.isArray() || terms.isEmpty() || terms.size() > 256) throw invalidResource();
            var concepts = new ArrayList<Concept>();
            var ids = new HashSet<String>();
            var seenForms = new HashSet<String>();
            for (JsonNode term : terms) {
                fields(term, Set.of("id", "languages"));
                String id = string(term.get("id"));
                if (!id.matches("[a-z][a-z0-9_]{0,63}") || !ids.add(id)) throw invalidResource();
                JsonNode languages = term.get("languages");
                fields(languages, LANGUAGES);
                var localized = new LinkedHashMap<String, Localized>();
                for (String language : LANGUAGE_ORDER) {
                    JsonNode entry = languages.get(language);
                    fields(entry, Set.of("canonical", "forms"));
                    String canonical = string(entry.get("canonical"));
                    JsonNode forms = entry.get("forms");
                    if (!forms.isArray() || forms.isEmpty() || forms.size() > 16) throw invalidResource();
                    var parsedForms = new ArrayList<Form>();
                    boolean containsCanonical = false;
                    for (JsonNode form : forms) {
                        String value = string(form);
                        String normalized = value.replaceAll("\\s+", " ");
                        if (language.equals("en")) normalized = normalized.toLowerCase(Locale.ROOT);
                        if (!seenForms.add(language + ":" + normalized)) throw invalidResource();
                        containsCanonical |= value.equals(canonical);
                        parsedForms.add(new Form(value, matchPattern(value, language)));
                    }
                    if (!containsCanonical) throw invalidResource();
                    localized.put(language, new Localized(canonical, List.copyOf(parsedForms)));
                }
                concepts.add(new Concept(id, Map.copyOf(localized)));
            }
            return new GameGlossary(version, concepts);
        } catch (IOException | IllegalArgumentException exception) {
            throw invalidResource();
        }
    }

    private static Pattern matchPattern(String value, String language) {
        String expression = java.util.Arrays.stream(value.split("\\s+"))
                .map(Pattern::quote).collect(java.util.stream.Collectors.joining("\\s+"));
        if (language.equals("en")) expression = "(?<![\\p{L}\\p{N}_])" + expression + "(?![\\p{L}\\p{N}_])";
        return Pattern.compile(expression, Pattern.CASE_INSENSITIVE | Pattern.UNICODE_CASE | Pattern.UNICODE_CHARACTER_CLASS);
    }

    private static String string(JsonNode value) {
        if (value == null || !value.isTextual() || value.asText().isBlank()
                || !value.asText().equals(value.asText().strip()) || value.asText().length() > 120
                || value.asText().codePoints().anyMatch(Character::isISOControl)) throw invalidResource();
        return value.asText();
    }

    private static void fields(JsonNode object, Set<String> expected) {
        if (object == null || !object.isObject() || object.size() != expected.size()) throw invalidResource();
        object.fieldNames().forEachRemaining(field -> {
            if (!expected.contains(field)) throw invalidResource();
        });
    }

    private static IllegalArgumentException invalidResource() {
        return new IllegalArgumentException("Invalid versioned game glossary resource");
    }
}
