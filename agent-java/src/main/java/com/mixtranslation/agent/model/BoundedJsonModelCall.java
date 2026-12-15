package com.mixtranslation.agent.model;

import com.fasterxml.jackson.core.JsonParser;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.time.Duration;
import java.util.List;
import java.util.Objects;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.FutureTask;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.function.Function;
import org.springframework.ai.chat.messages.SystemMessage;
import org.springframework.ai.chat.messages.UserMessage;
import org.springframework.ai.chat.model.ChatModel;
import org.springframework.ai.chat.model.ChatResponse;
import org.springframework.ai.chat.prompt.Prompt;

/** One bounded transport/JSON validation policy shared by translation and target identification. */
final class BoundedJsonModelCall {
    private final ChatModel chatModel;
    private final Duration timeout;
    private final int maxAttempts;
    private final ObjectMapper mapper = new ObjectMapper().enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS)
        .enable(JsonParser.Feature.STRICT_DUPLICATE_DETECTION);

    BoundedJsonModelCall(ChatModel chatModel, Duration timeout, int maxAttempts) {
        Objects.requireNonNull(timeout, "timeout");
        if (timeout.isZero() || timeout.isNegative() || timeout.compareTo(Duration.ofMinutes(2)) > 0)
            throw new IllegalArgumentException("Timeout must be within (0, 120] seconds");
        if (maxAttempts < 1 || maxAttempts > 2) throw new IllegalArgumentException("maxAttempts must be 1 or 2");
        this.chatModel = Objects.requireNonNull(chatModel, "chatModel");
        this.timeout = timeout;
        this.maxAttempts = maxAttempts;
    }

    <T> T call(String system, Object payload, Function<JsonNode, T> validate) {
        Prompt prompt;
        try { prompt = new Prompt(List.of(new SystemMessage(system), new UserMessage(mapper.writeValueAsString(payload)))); }
        catch (JsonProcessingException e) { throw new ModelFailure("MODEL_INVALID_INPUT", "Cannot encode model input"); }
        for (int attempt = 1; ; attempt++) {
            try { return validate.apply(parseResponse(invoke(prompt))); }
            catch (ModelFailure failure) {
                if (!failure.retryable() || attempt >= maxAttempts) throw failure;
                try { Thread.sleep(200); }
                catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                    throw new ModelFailure("MODEL_INTERRUPTED", "Model request was interrupted");
                }
            }
        }
    }

    private ChatResponse invoke(Prompt prompt) {
        FutureTask<ChatResponse> task = new FutureTask<>(() -> chatModel.call(prompt));
        Thread.ofVirtual().name("deepseek-json-request").start(task);
        try { return task.get(timeout.toNanos(), TimeUnit.NANOSECONDS); }
        catch (TimeoutException e) {
            task.cancel(true);
            throw new ModelFailure("MODEL_TIMEOUT", "Model request timed out", true);
        } catch (InterruptedException e) {
            task.cancel(true);
            Thread.currentThread().interrupt();
            throw new ModelFailure("MODEL_INTERRUPTED", "Model request was interrupted");
        } catch (ExecutionException e) {
            for (Throwable cause = e.getCause(); cause != null; cause = cause.getCause()) {
                if (cause instanceof ModelFailure failure) throw failure;
                if (cause instanceof java.net.http.HttpTimeoutException || cause instanceof java.net.SocketTimeoutException)
                    throw new ModelFailure("MODEL_TIMEOUT", "Model request timed out", true);
            }
            throw new ModelFailure("MODEL_API_ERROR", "Model provider request failed", true);
        }
    }

    private JsonNode parseResponse(ChatResponse response) {
        if (response == null || response.getResult() == null || response.getResult().getOutput() == null)
            throw new ModelFailure("MODEL_EMPTY", "Provider returned an empty response", true);
        if (!response.getResult().getOutput().getToolCalls().isEmpty())
            throw new ModelFailure("MODEL_INVALID_JSON", "Provider returned an unexpected tool call", true);
        String finish = response.getResult().getMetadata().getFinishReason();
        if (!"stop".equalsIgnoreCase(finish))
            throw new ModelFailure("MODEL_TRUNCATED", "Provider did not complete a normal text response", true);
        String content = response.getResult().getOutput().getText();
        if (content == null || content.isBlank()) throw new ModelFailure("MODEL_EMPTY", "Provider returned blank text", true);
        if (content.length() > 100_000) throw new ModelFailure("MODEL_INVALID_JSON", "Provider response exceeds size limit");
        try {
            JsonNode json = mapper.readTree(content);
            if (json == null || !json.isObject()) throw invalidStructure();
            return json;
        } catch (JsonProcessingException e) { throw new ModelFailure("MODEL_INVALID_JSON", "Provider returned invalid JSON", true); }
    }

    static ModelFailure invalidStructure() {
        return new ModelFailure("MODEL_INVALID_JSON", "Provider response failed structural validation", true);
    }
}
