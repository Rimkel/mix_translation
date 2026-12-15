package com.mixtranslation.agent.evaluation;

import com.mixtranslation.agent.config.ModelConfiguration;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import java.time.Duration;
import java.util.Map;
import static org.junit.jupiter.api.Assertions.*;

/** Explicit evaluation only; each eligible fixed case calls the model at most once. */
@Tag("target-eval")
@EnabledIfEnvironmentVariable(named = "RUN_TARGET_EVALUATION", matches = "true")
class ReplyTargetRealEvaluationIT {
    @Test void evaluateFrozenTargetRecognitionCases() throws Exception {
        String key = System.getenv("DEEPSEEK_API_KEY");
        assertTrue(key != null && !key.isBlank(), "DEEPSEEK_API_KEY is required");
        String model = System.getenv().getOrDefault("DEEPSEEK_MODEL", "deepseek-flash");
        var adapter = ModelConfiguration.createReplyTarget(key, model, Duration.ofSeconds(30), 1);
        var report = new ReplyTargetEvaluation().run(adapter, "deepseek", model);
        // Do not silently tune labels to force a pass. Persist measured quality, and fail unsafe automatic guesses.
        var metrics = (Map<?, ?>) report.get("metrics");
        assertEquals(0, report.get("model_error_count"), "Provider errors recorded in evaluation report");
        assertEquals(0, ((Map<?, ?>) metrics.get("ambiguity_forced_decision_rate")).get("numerator"),
                "Ambiguous automatic decisions require review; keep the original report");
    }
}
