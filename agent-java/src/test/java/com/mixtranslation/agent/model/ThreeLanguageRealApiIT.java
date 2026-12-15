package com.mixtranslation.agent.model;

import com.fasterxml.jackson.databind.node.ObjectNode;
import com.mixtranslation.agent.config.ModelConfiguration;
import com.mixtranslation.agent.core.SessionRepository;
import com.mixtranslation.agent.core.Workflow;
import com.mixtranslation.agent.protocol.Events.*;
import com.mixtranslation.agent.protocol.ProtocolCodec;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.security.MessageDigest;
import java.time.Duration;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.*;
import java.util.regex.Pattern;
import static org.junit.jupiter.api.Assertions.*;

/** Explicit paid check: six inbound events, one attempt each; no target-recognition calls. */
@Tag("real-api")
@EnabledIfEnvironmentVariable(named = "RUN_LANGUAGE_VERIFICATION", matches = "true")
class ThreeLanguageRealApiIT {
    @Test void englishJapaneseAndKoreanTranslateToChineseThroughTheWorkflow() throws Exception {
        var codec = new ProtocolCodec();
        byte[] fixture;
        try (var in = getClass().getResourceAsStream("/translation-to-zh-cases.json")) {
            assertNotNull(in);
            fixture = in.readAllBytes();
        }
        var cases = codec.mapper().readTree(fixture).path("cases");
        assertEquals(6, cases.size(), "Changing the paid call budget requires an explicit test update");
        var report = new LinkedHashMap<String, Object>();
        List<Map<String, Object>> results = new ArrayList<>();
        List<String> inputLines = new ArrayList<>(), outputLines = new ArrayList<>();
        report.put("verified_at", OffsetDateTime.now(ZoneOffset.ofHours(8)).toString());
        String modelName = System.getenv().getOrDefault("DEEPSEEK_MODEL", "deepseek-flash");
        report.put("model", modelName); report.put("target_language", "zh-CN");
        report.put("status", "failed"); report.put("max_calls", 6); report.put("attempts_per_call", 1);
        report.put("dataset_sha256", HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(fixture)));
        report.put("scope", "Six fixed inbound functional cases; schema, language detection and predefined semantic anchors, not a general quality benchmark.");
        report.put("cases", results);
        int[] calls = {0};
        String[] lastError = {null};
        long started = System.nanoTime();
        try {
            String key = System.getenv("DEEPSEEK_API_KEY");
            assertTrue(key != null && !key.isBlank(), "DEEPSEEK_API_KEY is missing from the test process");
            var provider = ModelConfiguration.createDeepSeek(key, modelName, Duration.ofSeconds(30), 1);
            TranslationModel measured = new TranslationModel() {
                @Override public Translation translate(String text, String language) {
                    return translate(TranslationRequest.simple(text, language));
                }
                @Override public Translation translate(TranslationRequest request) {
                if (++calls[0] > 6) throw new IllegalStateException("Live call budget exceeded");
                lastError[0] = null;
                try { return provider.translate(request); }
                catch (ModelFailure e) { lastError[0] = e.code(); throw e; }
                }
            };
            var workflow = new Workflow(codec, new SessionRepository(), measured, "zh-CN", 32, 12000,
                    (draft, context) -> { throw new AssertionError("Inbound translation must not perform target recognition"); });
            for (var sample : cases) {
                String id = sample.path("id").asText(), sourceLanguage = sample.path("source_language").asText();
                String raw = sample.path("text").asText();
                String time = OffsetDateTime.now(ZoneOffset.ofHours(8)).toString();
                ObjectNode payload = (ObjectNode) codec.tree(new ChatObserved(id, 1, raw, null, null, "fixture", time, null, null));
                payload.remove("metadata");
                var input = new Event("1.0", "chat.observed", "observed-" + id, "three-language-smoke", time, null, payload);
                String inputLine = codec.write(input);
                inputLines.add(inputLine);
                long caseStarted = System.nanoTime();
                String outputLine = codec.write(workflow.process(codec.read(inputLine)).orElseThrow());
                var output = codec.read(outputLine);
                outputLines.add(outputLine);
                String translation = output.payload().path("translated_text").asText("");
                String detected = output.payload().path("detected_source_language").asText();
                Map<String, Object> checks = new LinkedHashMap<>();
                checks.put("status_ready", "ready".equals(output.payload().path("status").asText()));
                checks.put("source_language", sourceLanguage.equals(Locale.forLanguageTag(detected).getLanguage()));
                checks.put("target_language", "zh-CN".equals(output.payload().path("target_language").asText()));
                checks.put("source_reference", id.equals(output.payload().path("source_message_id").asText())
                        && output.payload().path("source_revision").asInt() == 1 && output.requestId() == null
                        && "three-language-smoke".equals(output.sessionId()) && "chat.translated".equals(output.type()));
                checks.put("chinese_text", translation.codePoints().anyMatch(c -> Character.UnicodeScript.of(c) == Character.UnicodeScript.HAN));
                checks.put("no_untranslated_kana_or_hangul", translation.codePoints().noneMatch(c ->
                        Set.of(Character.UnicodeScript.HIRAGANA, Character.UnicodeScript.KATAKANA, Character.UnicodeScript.HANGUL)
                                .contains(Character.UnicodeScript.of(c))));
                int index = 0;
                for (var regex : sample.path("expected_patterns"))
                    checks.put("meaning_anchor_" + (++index), Pattern.compile(regex.asText(), Pattern.DOTALL).matcher(translation).find());
                boolean passed = checks.values().stream().allMatch(Boolean.TRUE::equals);
                Map<String, Object> row = new LinkedHashMap<>();
                row.put("id", id); row.put("source_language", sourceLanguage); row.put("original_text", raw);
                row.put("expected_meaning", sample.path("meaning").asText()); row.put("translated_text", translation);
                row.put("detected_source_language", detected); row.put("checks", checks); row.put("passed", passed);
                row.put("elapsed_ms", (System.nanoTime() - caseStarted) / 1_000_000.0);
                if (lastError[0] != null) row.put("error_code", lastError[0]);
                results.add(row);
                // Authentication or credit errors cannot improve by spending the rest of the call budget.
                if (Set.of("MODEL_HTTP_401", "MODEL_HTTP_402", "MODEL_HTTP_403").contains(String.valueOf(lastError[0]))) break;
            }
            assertEquals(6, results.size(), "Stopped early on authentication/account error; see safe report");
            assertTrue(results.stream().allMatch(r -> Boolean.TRUE.equals(r.get("passed"))), "A language/meaning check failed; see translation-to-zh-report.json");
            report.put("status", "passed");
        } finally {
            report.put("calls", calls[0]); report.put("passed_cases", results.stream().filter(r -> Boolean.TRUE.equals(r.get("passed"))).count());
            report.put("complete_result_ms", (System.nanoTime() - started) / 1_000_000.0);
            Files.createDirectories(Path.of("target"));
            codec.mapper().writerWithDefaultPrettyPrinter().writeValue(Path.of("target/translation-to-zh-report.json").toFile(), report);
            Files.writeString(Path.of("target/translation-to-zh-input.jsonl"), String.join("\n", inputLines) + "\n", StandardCharsets.UTF_8);
            Files.writeString(Path.of("target/translation-to-zh-output.jsonl"), String.join("\n", outputLines) + "\n", StandardCharsets.UTF_8);
        }
    }
}
