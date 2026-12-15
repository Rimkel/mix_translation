package com.mixtranslation.agent.core;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.mixtranslation.agent.model.MockTranslationModel;
import com.mixtranslation.agent.protocol.Events.ExplicitTarget;
import java.nio.file.*;
import java.util.*;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class FixedEvaluationTest {
    @Test void evaluateFixedAcceptanceCasesAndReportMetrics() throws Exception {
        var mapper = new ObjectMapper();
        JsonNode cases;
        try (var in = getClass().getResourceAsStream("/evaluation-cases.json")) {
            cases = mapper.readTree(in).path("cases");
        }
        int decisive = 0, jointCorrect = 0, ready = 0, ambiguous = 0, forced = 0, statusesCorrect = 0;
        List<Double> times = new ArrayList<>();
        List<Map<String, Object>> details = new ArrayList<>();
        for (JsonNode c : cases) {
            var f = new TestFixtures(new MockTranslationModel(), 50, 12000);
            long started = System.nanoTime();
            int index = 0;
            for (JsonNode chat : c.path("chats")) {
                f.process(f.chat("e" + (++index), chat.get(0).asText(), 1, chat.get(2).asText(), chat.get(1).asText()));
            }
            String messageId = nullable(c, "explicit_message_id");
            String language = nullable(c, "explicit_language");
            ExplicitTarget explicit = messageId == null && language == null ? null : new ExplicitTarget(messageId, language);
            var p = f.process(f.draft("d1", c.path("draft").asText(), null, explicit)).payload();
            double millis = (System.nanoTime() - started) / 1_000_000.0;
            times.add(millis);
            String actualStatus = p.path("status").asText();
            String expectedStatus = c.path("expected_status").asText();
            boolean isReady = actualStatus.equals("ready");
            if (isReady) ready++;
            if (expectedStatus.equals(actualStatus)) statusesCorrect++;
            boolean joint = false;
            if (expectedStatus.equals("ready")) {
                decisive++;
                joint = isReady && Objects.equals(nullable(c, "expected_message_id"), nullable(p.path("target"), "message_id"))
                        && Objects.equals(nullable(c, "expected_language"), nullable(p.path("target"), "language"));
                if (joint) jointCorrect++;
            } else {
                ambiguous++;
                if (isReady) forced++;
            }
            details.add(Map.of("id", c.path("id").asText(), "expected_status", expectedStatus,
                    "actual_status", actualStatus, "joint_correct", joint, "complete_result_ms", millis));
        }
        var sorted = times.stream().sorted().toList();
        Map<String, Object> report = new LinkedHashMap<>();
        report.put("backend", "mock");
        report.put("scope", "8 fixed developer-authored acceptance cases; labels await independent human review except the user-specified meal case. Not real-model translation quality or generalization evidence.");
        report.put("case_count", cases.size());
        report.put("object_language_joint_accuracy", Map.of("numerator", jointCorrect, "denominator", decisive, "rate", (double) jointCorrect / decisive));
        report.put("automatic_coverage", Map.of("numerator", ready, "denominator", cases.size(), "rate", (double) ready / cases.size()));
        report.put("ambiguity_forced_decision_rate", Map.of("numerator", forced, "denominator", ambiguous, "rate", (double) forced / ambiguous));
        report.put("status_accuracy", (double) statusesCorrect / cases.size());
        report.put("latency_scope", "Per case: ordered chat imports, inbound mock translations, snapshot, resolution, draft translation and schema validation; excludes JVM startup");
        report.put("complete_result_ms", Map.of("mean", times.stream().mapToDouble(Double::doubleValue).average().orElseThrow(),
                "p50", sorted.get((int) Math.ceil(sorted.size() * .50) - 1), "p95", sorted.get((int) Math.ceil(sorted.size() * .95) - 1)));
        report.put("cases", details);
        Files.createDirectories(Path.of("target"));
        mapper.writerWithDefaultPrettyPrinter().writeValue(Path.of("target/evaluation-report.json").toFile(), report);
        assertEquals(cases.size(), statusesCorrect, "See target/evaluation-report.json");
        assertEquals(decisive, jointCorrect, "Object and language must both match fixed expected values");
        assertEquals(0, forced, "Ambiguous cases must never provide an automatic proposal");
    }
    private static String nullable(JsonNode node, String key) {
        JsonNode value = node.get(key);
        return value == null || value.isNull() ? null : value.asText();
    }
}
