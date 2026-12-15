package com.mixtranslation.agent.config;

import org.springframework.ai.deepseek.api.DeepSeekApi;
import org.springframework.ai.deepseek.api.ResponseFormat;
import org.springframework.ai.model.SimpleApiKey;
import org.springframework.http.ResponseEntity;
import org.springframework.util.LinkedMultiValueMap;
import org.springframework.web.client.RestClient;
import org.springframework.web.reactive.function.client.WebClient;

/**
 * Spring AI 1.1.8 cannot deserialize ResponseFormat while merging ChatModel options.
 * Set this typed field after that merge, immediately before the dedicated API sends it.
 * Keep this shim local to the translation client; remove once an SDK upgrade passes the HTTP tests.
 */
final class JsonModeDeepSeekApi extends DeepSeekApi {
    JsonModeDeepSeekApi(String key, String baseUrl, RestClient.Builder restClientBuilder) {
        super(baseUrl, new SimpleApiKey(key), new LinkedMultiValueMap<>(), "/chat/completions", "/beta",
            restClientBuilder, WebClient.builder(), new ModelConfiguration.SafeErrorHandler());
    }

    @Override public ResponseEntity<ChatCompletion> chatCompletionEntity(ChatCompletionRequest request) {
        ChatCompletionRequest jsonRequest = new ChatCompletionRequest(request.messages(), request.model(),
            request.frequencyPenalty(), request.maxTokens(), request.presencePenalty(),
            ResponseFormat.builder().type(ResponseFormat.Type.JSON_OBJECT).build(), request.stop(), request.stream(),
            request.temperature(), request.topP(), request.logprobs(), request.topLogprobs(), request.tools(), request.toolChoice());
        return super.chatCompletionEntity(jsonRequest);
    }
}
