package com.mixtranslation.agent.model;

import com.mixtranslation.agent.config.ModelConfiguration;
import com.mixtranslation.agent.core.SessionRepository;
import com.mixtranslation.agent.core.Workflow;
import com.mixtranslation.agent.protocol.Events.*;
import com.mixtranslation.agent.protocol.ProtocolCodec;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import static org.junit.jupiter.api.Assertions.*;

/** Paid/network test: three translations plus one target decision, no retries. */
@Tag("real-api")
@EnabledIfEnvironmentVariable(named = "RUN_REAL_API_TESTS", matches = "true")
class DeepSeekRealApiIT {
    @Test void verifiesContextualWorkflowWithActualProvider() throws Exception {
        var codec = new ProtocolCodec();
        var report = new LinkedHashMap<String, Object>();
        List<Map<String, Object>> calls = new ArrayList<>();
        List<Event> outputs = new ArrayList<>();
        String key = System.getenv("DEEPSEEK_API_KEY");
        String modelName = System.getenv().getOrDefault("DEEPSEEK_MODEL", "deepseek-flash");
        report.put("run_id", System.getenv().getOrDefault("REAL_API_RUN_ID", java.util.UUID.randomUUID().toString()));
        report.put("verified_at", OffsetDateTime.now(ZoneOffset.ofHours(8)).toString());
        report.put("model", modelName);
        report.put("status", "failed");
        report.put("max_translation_calls", 3);
        report.put("max_model_calls", 4);
        report.put("attempts_per_translation", 1);
        report.put("scope", "Live transport and one fixed workflow case; not a translation-quality benchmark");
        report.put("calls", calls);
        long started = System.nanoTime();
        try {
            if (key == null || key.isBlank()) {
                report.put("status", "blocked_missing_key");
                fail("DEEPSEEK_API_KEY is missing from the test process environment");
            }
            TranslationModel provider = ModelConfiguration.createDeepSeek(key, modelName, Duration.ofSeconds(30), 1);
            TranslationModel measured = new TranslationModel() {
                @Override public Translation translate(String text, String language) {
                    return translate(TranslationRequest.simple(text, language));
                }
                @Override public Translation translate(TranslationRequest request) {
                if (calls.size() >= 4) throw new IllegalStateException("Live call budget exceeded");
                var call = new LinkedHashMap<String, Object>();
                calls.add(call);
                call.put("task", "translation");
                call.put("target_language", request.targetLanguage());
                long callStarted = System.nanoTime();
                try {
                    var value = provider.translate(request);
                    call.put("status", "ready");
                    call.put("detected_source_language", value.detectedLanguage());
                    return value;
                } catch (ModelFailure e) {
                    call.put("status", "failed");
                    call.put("error_code", e.code());
                    throw e;
                } finally { call.put("elapsed_ms", (System.nanoTime() - callStarted) / 1_000_000.0); }
                }
            };
            ReplyTargetModel targetProvider = ModelConfiguration.createReplyTarget(key, modelName, Duration.ofSeconds(30), 1);
            ReplyTargetModel measuredTarget = (draftText, context) -> {
                if (calls.size() >= 4) throw new IllegalStateException("Live call budget exceeded");
                var call = new LinkedHashMap<String, Object>();
                calls.add(call); call.put("task", "reply_target");
                long callStarted = System.nanoTime();
                try {
                    var value = targetProvider.identify(draftText, context);
                    call.put("status", value.status());
                    return value;
                } catch (ModelFailure e) {
                    call.put("status", "failed"); call.put("error_code", e.code()); throw e;
                } finally { call.put("elapsed_ms", (System.nanoTime() - callStarted) / 1_000_000.0); }
            };
            var workflow = new Workflow(codec, new SessionRepository(), measured, "zh-CN", 32, 12000, measuredTarget);
            String timestamp = "2026-11-01T00:00:00+08:00";
            var a = checked(codec, workflow, input(codec, "chat.observed", "observed-a", null,
                    new ChatObserved("message-a", 1, "I'm going to eat dinner.", "A", null, "fixture", timestamp, null, null)));
            outputs.add(a);
            assertEquals("ready", a.payload().path("status").asText(), "English inbound translation failed; see safe report");
            assertEquals("en", Locale.forLanguageTag(a.payload().path("detected_source_language").asText()).getLanguage());
            assertTrue(hasHan(a.payload().path("translated_text").asText()));
            var b = checked(codec, workflow, input(codec, "chat.observed", "observed-b", null,
                    new ChatObserved("message-b", 1, "お風呂に入ってきます。", "B", null, "fixture", timestamp, null, null)));
            outputs.add(b);
            assertEquals("ready", b.payload().path("status").asText(), "Japanese inbound translation failed; see safe report");
            assertEquals("ja", Locale.forLanguageTag(b.payload().path("detected_source_language").asText()).getLanguage());
            assertTrue(hasHan(b.payload().path("translated_text").asText()));
            String original = "吃完饭再一起玩。";
            var proposed = checked(codec, workflow, input(codec, "draft.requested", "draft-meal", "request-meal",
                    new DraftRequested("draft-1", 7, original, Workflow.sha256(original), "zh-CN", "observed-b", null, null)));
            outputs.add(proposed);
            assertEquals("ready", proposed.payload().path("status").asText(), "Outbound translation failed; see safe report");
            assertEquals("message-a", proposed.payload().path("target").path("message_id").asText());
            assertEquals("en", Locale.forLanguageTag(proposed.payload().path("target").path("language").asText()).getLanguage());
            assertEquals("request-meal", proposed.requestId());
            assertEquals(7, proposed.payload().path("draft_version").asInt());
            assertEquals(Workflow.sha256(original), proposed.payload().path("original_text_sha256").asText());
            String translated = proposed.payload().path("translated_text").asText();
            assertTrue(translated.matches("(?s).*[A-Za-z].*"));
            assertFalse(hasHan(translated));
            var ambiguous = checked(codec, workflow, input(codec, "draft.requested", "draft-short", "request-short",
                    new DraftRequested("draft-2", 1, "好", Workflow.sha256("好"), "zh-CN", null, null, null)));
            outputs.add(ambiguous);
            assertEquals("needs_selection", ambiguous.payload().path("status").asText());
            assertEquals(4, calls.size()); // Ambiguity must not cause a fifth paid call.
            report.put("status", "passed");
        } finally {
            report.put("translation_calls", calls.stream().filter(c -> "translation".equals(c.get("task"))).count());
            report.put("target_recognition_calls", calls.stream().filter(c -> "reply_target".equals(c.get("task"))).count());
            report.put("model_calls", calls.size());
            report.put("complete_result_ms", (System.nanoTime() - started) / 1_000_000.0);
            report.put("validated_outputs", outputs.stream().map(e -> codec.read(codec.write(e))).toList());
            Files.createDirectories(Path.of("target"));
            codec.mapper().writerWithDefaultPrettyPrinter().writeValue(Path.of("target/real-api-report.json").toFile(), report);
        }
    }
    private Event checked(ProtocolCodec codec, Workflow workflow, Event input) {
        return codec.read(codec.write(workflow.process(input).orElseThrow()));
    }
    private Event input(ProtocolCodec codec, String type, String id, String request, Object payload) {
        ObjectNode node = (ObjectNode) codec.tree(payload);
        node.remove("metadata");
        return codec.read(codec.write(new Event("1.0", type, id, "real-api-smoke", "2026-11-01T00:00:00+08:00", request, node)));
    }
    private boolean hasHan(String text) {
        return text.codePoints().anyMatch(c -> Character.UnicodeScript.of(c) == Character.UnicodeScript.HAN);
    }
}
