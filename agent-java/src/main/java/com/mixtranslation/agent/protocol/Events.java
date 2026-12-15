package com.mixtranslation.agent.protocol;

import com.fasterxml.jackson.databind.JsonNode;
import java.util.List;

/** Wire names are fixed by contracts/v1; strings preserve the caller's original values. */
public final class Events {
    private Events() {}
    public record Event(String schemaVersion, String type, String eventId, String sessionId,
                        String createdAt, String requestId, JsonNode payload) {}
    public record ChatObserved(String messageId, int revision, String rawText, String authorHint,
                               String channelHint, String source, String capturedAt, Double ocrConfidence,
                               JsonNode metadata) {}
    public record ExplicitTarget(String messageId, String language) {}
    public record DraftRequested(String draftId, int draftVersion, String originalText,
                                 String originalTextSha256, String nativeLanguage, String contextCutoff,
                                 ExplicitTarget explicitTarget, JsonNode metadata) {}
    public record DraftResult(String draftId, int draftVersion, String outcome, String reason, JsonNode metadata) {}
    public record Target(String messageId, String authorHint, String language) {}
    public record Error(String code, String message) {}
    public record ChatTranslated(String sourceMessageId, int sourceRevision, String translatedText,
                                 String targetLanguage, String detectedSourceLanguage, String status,
                                 Error error) {}
    public record DraftProposed(String draftId, int draftVersion, String originalTextSha256, String status,
                                String translatedText, Target target, List<String> evidenceMessageIds,
                                long contextVersion, List<Target> candidates, Error error) {}
}
