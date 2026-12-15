package com.mixtranslation.agent.evaluation;

import com.mixtranslation.agent.model.MockReplyTargetModel;
import org.junit.jupiter.api.Test;
import java.util.Map;
import static org.junit.jupiter.api.Assertions.*;

class ReplyTargetEvaluationTest {
    @Test void scoresFixedDatasetOfflineWithoutTreatingMockAsSemanticQuality() throws Exception {
        var report = new ReplyTargetEvaluation().run(new MockReplyTargetModel(), "mock", "finite-fixtures");
        var metrics = (Map<?, ?>) report.get("metrics");
        assertTrue((int) metrics.get("case_count") >= 24);
        assertEquals(0, ((Map<?, ?>) metrics.get("ambiguity_forced_decision_rate")).get("numerator"));
    }
}
