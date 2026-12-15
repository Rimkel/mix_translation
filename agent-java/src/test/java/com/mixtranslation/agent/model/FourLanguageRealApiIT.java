package com.mixtranslation.agent.model;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.mixtranslation.agent.config.ModelConfiguration;
import com.mixtranslation.agent.core.SessionRepository;
import com.mixtranslation.agent.core.Workflow;
import com.mixtranslation.agent.protocol.Events.*;
import com.mixtranslation.agent.protocol.ProtocolCodec;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.time.Duration;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import java.util.regex.Pattern;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import static org.junit.jupiter.api.Assertions.assertEquals;

/** Opt-in paid regression: exactly 24 direction fixtures + 4 contextual fixtures, at most 28 requests. */
@Tag("real-api")
@EnabledIfEnvironmentVariable(named = "RUN_FOUR_LANGUAGE_REGRESSION", matches = "true")
class FourLanguageRealApiIT {
    private static final int MAX_CALLS = 28;
    private static final String FIXTURE_TIME = "2026-12-12T12:00:00+08:00";
    private static final Set<String> FATAL_PROVIDER_CODES = Set.of("MODEL_HTTP_401", "MODEL_HTTP_402", "MODEL_HTTP_403");

    private record Case(String group, JsonNode fixture, List<Pattern> expected, List<Pattern> forbidden) {
        String id() { return fixture.path("id").asText(); }
        String source() { return fixture.path("source_language").asText(); }
        String target() { return fixture.path("target_language").asText(); }
        String text() { return fixture.path("text").asText(); }
        String targetMessageId() { return fixture.path("reply_to_message_id").isTextual() ? fixture.path("reply_to_message_id").asText() : null; }
        String direction() { return source() + "->" + target(); }
    }

    @Test void verifiesFrozenFourLanguageDirectionsAndContextThroughTheWorkflow() throws Exception {
        ProtocolCodec codec = new ProtocolCodec();
        var report = new LinkedHashMap<String, Object>();
        List<Map<String, Object>> results = new ArrayList<>();
        List<Map<String, Object>> calls = new ArrayList<>();
        List<String> inputLines = new ArrayList<>();
        List<String> outputLines = new ArrayList<>();
        AtomicInteger targetCalls = new AtomicInteger();
        AtomicReference<String> stopCode = new AtomicReference<>();
        AtomicReference<String> currentCase = new AtomicReference<>();
        String configuredModel = System.getenv().getOrDefault("DEEPSEEK_MODEL", "deepseek-flash");
        String safeModel = configuredModel.matches("[A-Za-z0-9._:/-]{1,128}") ? configuredModel : "invalid-model-setting";
        report.put("run_id", System.getenv().getOrDefault("FOUR_LANGUAGE_RUN_ID", java.util.UUID.randomUUID().toString()));
        report.put("verified_at", OffsetDateTime.now(ZoneOffset.ofHours(8)).toString());
        report.put("provider", "deepseek"); report.put("requested_model", safeModel);
        report.put("translation_prompt_version", DeepSeekTranslationModel.PROMPT_VERSION);
        report.put("spring_boot_version", "3.5.15"); report.put("spring_ai_version", "1.1.8");
        report.put("max_model_calls", MAX_CALLS); report.put("timeout_seconds_per_call", 30);
        report.put("attempts_per_call", 1); report.put("retry_count", 0);
        report.put("scope", "24 frozen directed-language cases and 4 fixed-context cases through Workflow; every target is explicit. Automatic target accuracy is outside this evaluation.");
        report.put("limitations", "Pattern checks are provisional developer-authored checks, not complete semantic grading. Independent bilingual review is pending. Only the English context case checks an omitted referent; the other three check explicit first-person subject and negation fidelity.");
        report.put("context_setup", "Contextual chat.observed inputs are schema-validated, then loaded through repository.first/observe/language using frozen language annotations. Inbound translation is intentionally bypassed, costing zero API requests. Replaying the input JSONL normally would translate observations and is not the same call budget.");
        report.put("status", "failed"); report.put("cases", results); report.put("calls", calls);
        report.put("input_jsonl", "target/four-language-input.jsonl");
        report.put("output_jsonl", "target/four-language-output.jsonl");
        long started = System.nanoTime();
        try {
            List<Case> fixtures = new ArrayList<>();
            fixtures.addAll(load(codec, "/four-language-regression.json", "directions", 24, report));
            fixtures.addAll(load(codec, "/context-translation-cases.json", "context", 4, report));
            if (fixtures.size() != MAX_CALLS) throw new IllegalArgumentException("Unexpected fixture count");
            var directions = fixtures.stream().filter(sample -> sample.group().equals("directions"))
                    .collect(java.util.stream.Collectors.groupingBy(Case::direction, java.util.stream.Collectors.counting()));
            if (directions.size() != 12 || directions.values().stream().anyMatch(count -> count != 2)
                    || fixtures.stream().map(Case::id).distinct().count() != MAX_CALLS)
                throw new IllegalArgumentException("Expected twelve distinct directions, two cases each, and unique IDs");
            report.put("fixture_checks_frozen_before_calls", true);
            report.put("fixture_checks_frozen_at", OffsetDateTime.now(ZoneOffset.ofHours(8)).toString());

            String key = System.getenv("DEEPSEEK_API_KEY");
            TranslationModel provider = null;
            if (key == null || key.isBlank()) stopCode.set("MISSING_API_KEY");
            else if (!safeModel.equals(configuredModel)) stopCode.set("INVALID_MODEL_SETTING");
            else provider = ModelConfiguration.createDeepSeek(key, configuredModel, Duration.ofSeconds(30), 1);
            TranslationModel delegate = provider;
            TranslationModel measured = new TranslationModel() {
                @Override public Translation translate(String text, String targetLanguage) {
                    return translate(TranslationRequest.simple(text, targetLanguage));
                }
                @Override public Translation translate(TranslationRequest request) {
                    if (stopCode.get() != null || calls.size() >= MAX_CALLS)
                        throw new ModelFailure("CALL_BUDGET_STOPPED", "Live regression request budget is stopped");
                    Map<String, Object> call = new LinkedHashMap<>();
                    calls.add(call);
                    call.put("case_id", currentCase.get()); call.put("call_number", calls.size());
                    call.put("task", "translation"); call.put("request", codec.tree(request));
                    long callStarted = System.nanoTime();
                    try {
                        Translation translated = delegate.translate(request);
                        call.put("status", "ready");
                        call.put("detected_source_language", translated.detectedLanguage());
                        return translated;
                    } catch (ModelFailure failure) {
                        String code = safeCode(failure.code());
                        call.put("status", "failed"); call.put("error_code", code);
                        if (FATAL_PROVIDER_CODES.contains(code)) stopCode.set(code);
                        throw new ModelFailure(code, "Live regression model request failed");
                    } catch (RuntimeException failure) {
                        call.put("status", "failed"); call.put("error_code", "UNEXPECTED_MODEL_ERROR");
                        throw new ModelFailure("UNEXPECTED_MODEL_ERROR", "Live regression model request failed");
                    } finally { call.put("elapsed_ms", elapsed(callStarted)); }
                }
            };
            ReplyTargetModel targetForbidden = (draft, context) -> {
                targetCalls.incrementAndGet();
                throw new ModelFailure("UNEXPECTED_TARGET_CALL", "Explicit regression targets must bypass identification");
            };
            for (Case fixture : fixtures) {
                Map<String, Object> row = new LinkedHashMap<>();
                results.add(row);
                row.put("case_id", fixture.id()); row.put("group", fixture.group());
                row.put("direction", fixture.direction()); row.put("source_language", fixture.source());
                row.put("target_language", fixture.target()); row.put("original_text", fixture.text());
                row.put("expected_meaning_zh", fixture.fixture().path("expected_meaning_zh").asText());
                row.put("expected_patterns", fixture.expected().stream().map(Pattern::pattern).toList());
                row.put("forbidden_patterns", fixture.forbidden().stream().map(Pattern::pattern).toList());
                row.put("status", "not_run"); row.put("passed", false); row.put("elapsed_ms", 0.0);
                if (stopCode.get() != null) { row.put("error_code", stopCode.get()); continue; }
                currentCase.set(fixture.id());
                long caseStarted = System.nanoTime();
                int callsBefore = calls.size();
                List<String> failures = new ArrayList<>();
                try {
                    var repository = new SessionRepository();
                    var workflow = new Workflow(codec, repository, measured, "zh-CN", 32, 12000, targetForbidden);
                    String sessionId = "four-language-" + fixture.id();
                    row.put("session_id", sessionId);
                    String cutoff = preloadContext(codec, repository, fixture, sessionId, inputLines);
                    row.put("preannotated_context", fixture.fixture().path("context"));
                    int draftVersion = 17;
                    String requestId = "request-" + fixture.id();
                    String hash = Workflow.sha256(fixture.text());
                    var payload = new DraftRequested("draft-" + fixture.id(), draftVersion, fixture.text(), hash,
                        fixture.source(), cutoff, new ExplicitTarget(fixture.targetMessageId(), fixture.target()),
                        codec.tree(Map.of("fixed_case_id", fixture.id(), "fixture_group", fixture.group())));
                    Event input = event(codec, "draft.requested", "draft-event-" + fixture.id(), sessionId, requestId, payload);
                    inputLines.add(codec.write(input));
                    Event output = workflow.process(input).orElseThrow();
                    String encoded = codec.write(output);
                    Event validated = codec.read(encoded);
                    outputLines.add(encoded);
                    row.put("output_schema_valid", true);
                    row.put("output", codec.tree(validated));
                    row.put("context_version", validated.payload().path("context_version").asLong());
                    check(validated.type().equals("draft.proposed"), "output_type", failures);
                    check(validated.sessionId().equals(sessionId), "session_id_echo", failures);
                    check(validated.requestId().equals(requestId), "request_id_echo", failures);
                    check(validated.payload().path("draft_id").asText().equals(payload.draftId()), "draft_id_echo", failures);
                    check(validated.payload().path("draft_version").asInt() == draftVersion, "draft_version_echo", failures);
                    check(validated.payload().path("original_text_sha256").asText().equals(hash), "original_sha256_echo", failures);
                    check(input.payload().path("original_text").asText().equals(fixture.text()), "original_text_unchanged", failures);
                    check(validated.payload().path("context_version").asLong() == repository.version(sessionId), "fixed_context_version", failures);
                    check(validated.payload().path("status").asText().equals("ready"), "ready_status", failures);
                    check(validated.payload().path("target").path("language").asText().equals(fixture.target()), "explicit_target_language", failures);
                    JsonNode targetId = validated.payload().path("target").path("message_id");
                    check(fixture.targetMessageId() == null ? targetId.isNull() : fixture.targetMessageId().equals(targetId.asText()), "explicit_target_message", failures);
                    String translatedText = validated.payload().path("translated_text").asText("");
                    row.put("translated_text", translatedText);
                    List<Boolean> patternChecks = fixture.expected().stream().map(pattern -> pattern.matcher(translatedText).find()).toList();
                    List<Boolean> forbiddenChecks = fixture.forbidden().stream().map(pattern -> !pattern.matcher(translatedText).find()).toList();
                    row.put("expected_pattern_passes", patternChecks); row.put("forbidden_pattern_absent", forbiddenChecks);
                    check(patternChecks.stream().allMatch(Boolean::booleanValue), "expected_patterns", failures);
                    check(forbiddenChecks.stream().allMatch(Boolean::booleanValue), "forbidden_patterns", failures);
                    check(calls.size() - callsBefore == 1, "exactly_one_translation_call", failures);
                    if (calls.size() > callsBefore) {
                        Map<String, Object> call = calls.getLast();
                        row.put("translation_request", call.get("request"));
                        row.put("model_elapsed_ms", call.get("elapsed_ms"));
                        row.put("detected_source_language", call.get("detected_source_language"));
                        if (call.containsKey("error_code")) row.put("error_code", call.get("error_code"));
                        Object detected = call.get("detected_source_language");
                        check(detected instanceof String tag && Locale.forLanguageTag(tag).getLanguage().equals(Locale.forLanguageTag(fixture.source()).getLanguage()), "detected_source_language", failures);
                    }
                    row.put("status", failures.isEmpty() ? "passed" : "failed");
                    row.put("passed", failures.isEmpty());
                } catch (Exception failure) {
                    row.put("status", "failed"); row.put("error_code", "HARNESS_CASE_ERROR");
                    failures.add("safe_case_exception");
                } finally {
                    row.put("failures", failures); row.put("model_calls", calls.size() - callsBefore);
                    row.put("elapsed_ms", elapsed(caseStarted));
                    System.out.printf("Fixed regression case %s: %s%n", fixture.id(), row.get("status"));
                }
            }
            report.put("status", results.stream().allMatch(row -> Boolean.TRUE.equals(row.get("passed"))) ? "passed" : "failed");
        } catch (Exception failure) {
            report.put("status", "failed"); report.put("error_code", "HARNESS_SETUP_ERROR");
        } finally {
            report.put("stop_code", stopCode.get()); report.put("model_calls", calls.size());
            report.put("target_identification_calls", targetCalls.get());
            report.put("complete_result_ms", elapsed(started));
            report.put("directions_group", summarize(results, "directions", 24));
            report.put("context_group", summarize(results, "context", 4));
            report.put("per_direction", perDirection(results));
            Files.createDirectories(Path.of("target"));
            Files.writeString(Path.of("target/four-language-input.jsonl"), lines(inputLines), StandardCharsets.UTF_8);
            Files.writeString(Path.of("target/four-language-output.jsonl"), lines(outputLines), StandardCharsets.UTF_8);
            codec.mapper().writerWithDefaultPrettyPrinter().writeValue(Path.of("target/four-language-report.json").toFile(), report);
        }
        assertEquals(0, targetCalls.get(), "Explicit-target regression unexpectedly invoked target identification; see safe report");
        assertEquals("passed", report.get("status"), "Fixed live regression has failures or unrun cases; see target/four-language-report.json");
        assertEquals(MAX_CALLS, calls.size(), "A successful full run must use exactly the frozen 28-call budget");
    }

    private static List<Case> load(ProtocolCodec codec, String resource, String group, int expectedCount,
                                   Map<String, Object> report) throws Exception {
        byte[] bytes;
        try (InputStream stream = FourLanguageRealApiIT.class.getResourceAsStream(resource)) {
            if (stream == null) throw new IllegalArgumentException("Missing frozen fixture");
            bytes = stream.readAllBytes();
        }
        report.put(group + "_fixture_sha256", HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(bytes)));
        JsonNode root = codec.mapper().readTree(bytes);
        report.put(group + "_fixture_version", root.path("version").asText());
        if (!root.path("cases").isArray() || root.path("cases").size() != expectedCount)
            throw new IllegalArgumentException("Unexpected frozen fixture count");
        List<Case> cases = new ArrayList<>();
        for (JsonNode item : root.path("cases")) {
            List<Pattern> expected = new ArrayList<>(); List<Pattern> forbidden = new ArrayList<>();
            for (JsonNode pattern : item.path("expected_patterns")) expected.add(Pattern.compile(pattern.asText()));
            for (JsonNode pattern : item.path("forbidden_patterns")) forbidden.add(Pattern.compile(pattern.asText()));
            if (expected.isEmpty() || item.path("id").asText().isBlank() || item.path("text").asText().isBlank())
                throw new IllegalArgumentException("Incomplete frozen fixture");
            cases.add(new Case(group, item.deepCopy(), List.copyOf(expected), List.copyOf(forbidden)));
        }
        return List.copyOf(cases);
    }

    private static String preloadContext(ProtocolCodec codec, SessionRepository repository, Case fixture,
                                         String sessionId, List<String> inputs) {
        String cutoff = null;
        for (JsonNode message : fixture.fixture().path("context")) {
            String id = message.path("message_id").asText();
            ChatObserved observed = new ChatObserved(id, message.path("revision").asInt(), message.path("raw_text").asText(),
                nullableText(message, "author_hint"), nullableText(message, "channel_hint"), "fixture", FIXTURE_TIME, null,
                codec.tree(Map.of("fixed_case_id", fixture.id(), "preannotated_language", message.path("language").asText())));
            Event input = event(codec, "chat.observed", "observed-" + fixture.id() + "-" + id, sessionId, null, observed);
            inputs.add(codec.write(input));
            if (!repository.first(input) || !repository.observe(input, observed)) throw new IllegalStateException("Duplicate fixture fact");
            repository.language(input, observed, message.path("language").asText());
            cutoff = input.eventId();
        }
        return cutoff;
    }

    private static Event event(ProtocolCodec codec, String type, String id, String session, String request, Object payload) {
        ObjectNode node = (ObjectNode) codec.tree(payload);
        if (node.path("metadata").isNull()) node.remove("metadata");
        return codec.read(codec.write(new Event("1.0", type, id, session, FIXTURE_TIME, request, node)));
    }
    private static Map<String, Object> summarize(List<Map<String, Object>> rows, String group, int planned) {
        var selected = rows.stream().filter(row -> group.equals(row.get("group"))).toList();
        long passed = selected.stream().filter(row -> Boolean.TRUE.equals(row.get("passed"))).count();
        long run = selected.stream().filter(row -> !"not_run".equals(row.get("status"))).count();
        return Map.of("planned", planned, "executed", run, "passed", passed, "failed_or_not_run", planned - passed,
            "pass_rate_over_planned", (double) passed / planned, "latency_ms", latency(selected));
    }
    private static Map<String, Object> perDirection(List<Map<String, Object>> rows) {
        Map<String, List<Map<String, Object>>> groups = new LinkedHashMap<>();
        rows.stream().filter(row -> "directions".equals(row.get("group"))).forEach(row ->
            groups.computeIfAbsent(row.get("direction").toString(), ignored -> new ArrayList<>()).add(row));
        Map<String, Object> summary = new LinkedHashMap<>();
        groups.forEach((direction, selected) -> summary.put(direction, Map.of("planned", selected.size(),
            "passed", selected.stream().filter(row -> Boolean.TRUE.equals(row.get("passed"))).count(), "latency_ms", latency(selected))));
        return summary;
    }
    private static Map<String, Object> latency(List<Map<String, Object>> rows) {
        double[] values = rows.stream().filter(row -> !"not_run".equals(row.get("status")))
                .mapToDouble(row -> ((Number) row.get("elapsed_ms")).doubleValue()).sorted().toArray();
        if (values.length == 0) return Map.of("sample_count", 0);
        return Map.of("sample_count", values.length, "mean", java.util.Arrays.stream(values).average().orElseThrow(),
                "p50", values[(int) Math.ceil(values.length * 0.5) - 1],
                "p95", values[(int) Math.ceil(values.length * 0.95) - 1],
                "min", values[0], "max", values[values.length - 1]);
    }
    private static String nullableText(JsonNode node, String field) { return node.path(field).isTextual() ? node.path(field).asText() : null; }
    private static void check(boolean condition, String check, List<String> failures) { if (!condition) failures.add(check); }
    private static double elapsed(long started) { return (System.nanoTime() - started) / 1_000_000.0; }
    private static String safeCode(String code) { return code != null && code.matches("[A-Z0-9_]{1,64}") ? code : "MODEL_ERROR"; }
    private static String lines(List<String> lines) { return lines.isEmpty() ? "" : String.join("\n", lines) + "\n"; }
}
