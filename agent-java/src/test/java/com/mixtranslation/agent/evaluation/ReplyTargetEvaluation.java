package com.mixtranslation.agent.evaluation;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.mixtranslation.agent.core.SessionRepository;
import com.mixtranslation.agent.core.TargetResolver;
import com.mixtranslation.agent.core.Workflow;
import com.mixtranslation.agent.model.ModelFailure;
import com.mixtranslation.agent.model.ReplyTargetModel;
import com.mixtranslation.agent.protocol.Events.*;
import java.nio.file.*;
import java.security.MessageDigest;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.*;

/** Fixed labels are compared in code. Neither the provider nor another model grades its answers. */
final class ReplyTargetEvaluation {
    private final ObjectMapper json = new ObjectMapper();
    Map<String, Object> run(ReplyTargetModel backend, String backendName, String modelName) throws Exception {
        byte[] fixture;
        try (var in = getClass().getResourceAsStream("/reply-target-cases.json")) {
            if (in == null) throw new IllegalStateException("Missing frozen evaluation dataset");
            fixture = in.readAllBytes();
        }
        var dataset = json.readTree(fixture);
        var cases = dataset.path("cases");
        if (cases.isEmpty() || cases.size() > 40) throw new IllegalStateException("Evaluation budget must be 1..40 cases");
        List<Map<String, Object>> details = new ArrayList<>();
        int[] calls = {0};
        List<String> errors = new ArrayList<>();
        ReplyTargetModel measured = (draft, context) -> {
            if (++calls[0] > cases.size()) throw new IllegalStateException("Evaluation call budget exceeded");
            try { return backend.identify(draft, context); }
            catch (ModelFailure e) { errors.add(e.code()); throw e; }
        };
        var resolver = new TargetResolver(measured);
        long evaluationStarted = System.nanoTime();
        for (var c : cases) {
            List<SessionRepository.Message> context = new ArrayList<>();
            for (var m : c.path("context")) {
                context.add(new SessionRepository.Message(new ChatObserved(m.path("message_id").asText(), 1,
                        m.path("raw_text").asText(), nullable(m, "author_hint"), nullable(m, "channel_hint"),
                        "fixture", "2026-11-01T00:00:00+08:00", null, null), m.path("language").asText()));
            }
            JsonNode explicit = c.get("explicit_target");
            ExplicitTarget target = explicit == null || explicit.isNull() ? null
                    : new ExplicitTarget(nullable(explicit, "message_id"), nullable(explicit, "language"));
            boolean isExplicit = target != null && (target.messageId() != null || target.language() != null);
            String draft = c.path("draft").asText();
            var request = new DraftRequested(c.path("id").asText(), 1, draft, Workflow.sha256(draft), "zh-CN", null, target, null);
            int before = calls[0], errorsBefore = errors.size();
            long started = System.nanoTime();
            var result = resolver.resolve(request, new SessionRepository.Snapshot(context.size(), context));
            double millis = (System.nanoTime() - started) / 1_000_000.0;
            String actualStatus = result.target() == null ? "needs_selection" : "ready";
            String expectedStatus = c.path("expected_status").asText();
            boolean joint = "ready".equals(actualStatus) && "ready".equals(expectedStatus)
                    && Objects.equals(result.target().messageId(), nullable(c, "expected_message_id"))
                    && Objects.equals(result.target().language(), nullable(c, "expected_language"));
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("id", c.path("id").asText()); row.put("category", c.path("category").asText());
            row.put("partition", c.path("partition").asText()); row.put("explicit", isExplicit);
            row.put("expected_status", expectedStatus); row.put("expected_message_id", nullable(c, "expected_message_id"));
            row.put("expected_language", nullable(c, "expected_language")); row.put("actual_status", actualStatus);
            row.put("actual_message_id", result.target() == null ? null : result.target().messageId());
            row.put("actual_language", result.target() == null ? null : result.target().language());
            row.put("evidence_message_ids", result.evidence());
            row.put("candidate_message_ids", result.candidates().stream().map(Target::messageId).toList());
            row.put("joint_correct", joint); row.put("resolution_result_ms", millis);
            row.put("model_calls", calls[0] - before); row.put("model_error_codes", List.copyOf(errors.subList(errorsBefore, errors.size())));
            details.add(row);
        }
        Map<String, Object> report = new LinkedHashMap<>();
        report.put("run_id", System.getenv().getOrDefault("TARGET_EVALUATION_RUN_ID", UUID.randomUUID().toString()));
        report.put("status", "completed");
        report.put("verified_at", OffsetDateTime.now(ZoneOffset.ofHours(8)).toString());
        report.put("backend", backendName); report.put("model", modelName); report.put("resolver_version", "c1");
        report.put("dataset_version", dataset.path("version").asText());
        report.put("dataset_sha256", HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(fixture)));
        report.put("scope", "Fixed developer-authored provisional labels; independent human review pending. Annotated context languages isolate recipient recognition. No model grading.");
        report.put("latency_scope", "Full target-resolution result including explicit/ambiguity guards, model call and validation; excludes inbound and draft translation, JVM startup. End-to-end workflow timing is reported separately.");
        report.put("model_calls", calls[0]); report.put("model_error_count", errors.size());
        report.put("metrics", metrics(details));
        report.put("automatic_only", metrics(details.stream().filter(r -> !(boolean) r.get("explicit")).toList()));
        report.put("holdout", metrics(details.stream().filter(r -> "holdout".equals(r.get("partition"))).toList()));
        report.put("wall_time_ms", (System.nanoTime() - evaluationStarted) / 1_000_000.0);
        report.put("cases", details);
        Files.createDirectories(Path.of("target"));
        json.writerWithDefaultPrettyPrinter().writeValue(Path.of("target/reply-target-evaluation-" + backendName + ".json").toFile(), report);
        return report;
    }
    private Map<String, Object> metrics(List<Map<String, Object>> rows) {
        int decisive = 0, correct = 0, ambiguous = 0, forced = 0, ready = 0, statuses = 0, automaticCases = 0, automaticReady = 0;
        List<Double> times = new ArrayList<>();
        for (var row : rows) {
            boolean isReady = "ready".equals(row.get("actual_status"));
            boolean expectedReady = "ready".equals(row.get("expected_status"));
            if (expectedReady) decisive++; else { ambiguous++; if (isReady) forced++; }
            if ((boolean) row.get("joint_correct")) correct++;
            if (isReady) ready++;
            if (row.get("actual_status").equals(row.get("expected_status"))) statuses++;
            if (!(boolean) row.get("explicit")) { automaticCases++; if (isReady) automaticReady++; }
            times.add((Double) row.get("resolution_result_ms"));
        }
        times.sort(Double::compare);
        Map<String, Object> metrics = new LinkedHashMap<>();
        metrics.put("case_count", rows.size());
        metrics.put("object_language_joint_accuracy", fraction(correct, decisive));
        metrics.put("automatic_coverage", fraction(automaticReady, automaticCases));
        metrics.put("proposal_coverage_including_explicit", fraction(ready, rows.size()));
        metrics.put("ambiguity_forced_decision_rate", fraction(forced, ambiguous));
        metrics.put("status_accuracy", fraction(statuses, rows.size()));
        metrics.put("resolution_result_ms", times.isEmpty() ? Map.of() : Map.of("mean", times.stream().mapToDouble(Double::doubleValue).average().orElseThrow(),
                "p50", times.get((int)Math.ceil(times.size() * .5) - 1), "p95", times.get((int)Math.ceil(times.size() * .95) - 1)));
        return metrics;
    }
    private Map<String, Object> fraction(int numerator, int denominator) {
        Map<String, Object> fraction = new LinkedHashMap<>();
        fraction.put("numerator", numerator); fraction.put("denominator", denominator);
        fraction.put("rate", denominator == 0 ? null : (double)numerator / denominator);
        return fraction;
    }
    private String nullable(JsonNode node, String field) { var v = node.get(field); return v == null || v.isNull() ? null : v.asText(); }
}
