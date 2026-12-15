package com.mixtranslation.agent.config;

import com.mixtranslation.agent.model.DeepSeekTranslationModel;
import com.mixtranslation.agent.model.DeepSeekReplyTargetModel;
import com.mixtranslation.agent.model.MockTranslationModel;
import com.mixtranslation.agent.model.MockReplyTargetModel;
import com.mixtranslation.agent.model.ModelFailure;
import com.mixtranslation.agent.model.TranslationModel;
import com.mixtranslation.agent.model.ReplyTargetModel;
import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.time.Duration;
import org.springframework.ai.deepseek.DeepSeekChatModel;
import org.springframework.ai.deepseek.DeepSeekChatOptions;
import org.springframework.ai.deepseek.api.DeepSeekApi;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.HttpMethod;
import org.springframework.http.client.ClientHttpResponse;
import org.springframework.http.client.JdkClientHttpRequestFactory;
import org.springframework.retry.support.RetryTemplate;
import org.springframework.web.client.ResponseErrorHandler;
import org.springframework.web.client.RestClient;

@Configuration
public class ModelConfiguration {
    @Bean
    TranslationModel translationModel(@Value("${agent.model:mock}") String adapter,
        @Value("${agent.deepseek.api-key:}") String apiKey,
        @Value("${agent.deepseek.model:deepseek-flash}") String model,
        @Value("${agent.deepseek.timeout-seconds:30}") int timeoutSeconds,
        @Value("${agent.deepseek.max-attempts:2}") int maxAttempts) {
        if ("mock".equals(adapter)) return new MockTranslationModel();
        if (!"deepseek".equals(adapter)) throw new IllegalArgumentException("agent.model must be mock or deepseek");
        return createDeepSeek(apiKey, model, Duration.ofSeconds(timeoutSeconds), maxAttempts);
    }

    @Bean
    ReplyTargetModel replyTargetModel(@Value("${agent.model:mock}") String adapter,
        @Value("${agent.deepseek.api-key:}") String apiKey,
        @Value("${agent.deepseek.model:deepseek-flash}") String model,
        @Value("${agent.deepseek.timeout-seconds:30}") int timeoutSeconds,
        @Value("${agent.deepseek.max-attempts:2}") int maxAttempts) {
        if ("mock".equals(adapter)) return new MockReplyTargetModel();
        if (!"deepseek".equals(adapter)) throw new IllegalArgumentException("agent.model must be mock or deepseek");
        return createReplyTarget(apiKey, model, Duration.ofSeconds(timeoutSeconds), maxAttempts);
    }

    public static TranslationModel createDeepSeek(String apiKey, String model, Duration timeout, int maxAttempts) {
        DeepSeekApi api = createApi(apiKey, model, timeout);
        return createDeepSeek(api, model, timeout, maxAttempts);
    }

    public static ReplyTargetModel createReplyTarget(String apiKey, String model, Duration timeout, int maxAttempts) {
        return createReplyTarget(createApi(apiKey, model, timeout), model, timeout, maxAttempts);
    }

    private static DeepSeekApi createApi(String apiKey, String model, Duration timeout) {
        if (apiKey == null || apiKey.isBlank()) throw new IllegalArgumentException("DEEPSEEK_API_KEY is required for deepseek");
        if (model == null || model.isBlank()) throw new IllegalArgumentException("DEEPSEEK_MODEL must be nonblank");
        return new JsonModeDeepSeekApi(apiKey, "https://api.deepseek.com", httpClientBuilder(timeout));
    }

    // Package-private seams let transport tests use loopback without making production endpoints configurable.
    static RestClient.Builder httpClientBuilder(Duration timeout) {
        HttpClient http = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(10)).build();
        JdkClientHttpRequestFactory factory = new JdkClientHttpRequestFactory(http);
        factory.setReadTimeout(timeout);
        return RestClient.builder().requestFactory(factory);
    }

    static TranslationModel createDeepSeek(DeepSeekApi api, String model, Duration timeout, int maxAttempts) {
        return new DeepSeekTranslationModel(createChatModel(api, model), timeout, maxAttempts);
    }

    static ReplyTargetModel createReplyTarget(DeepSeekApi api, String model, Duration timeout, int maxAttempts) {
        return new DeepSeekReplyTargetModel(createChatModel(api, model), timeout, maxAttempts);
    }

    private static DeepSeekChatModel createChatModel(DeepSeekApi api, String model) {
        DeepSeekChatOptions options = DeepSeekChatOptions.builder().model(model).temperature(0.0).maxTokens(2048)
            .internalToolExecutionEnabled(false).build();
        return DeepSeekChatModel.builder().deepSeekApi(api).defaultOptions(options)
            .retryTemplate(RetryTemplate.builder().maxAttempts(1).build()).build();
    }

    static final class SafeErrorHandler implements ResponseErrorHandler {
        @Override public boolean hasError(ClientHttpResponse response) throws IOException { return response.getStatusCode().isError(); }
        @Override public void handleError(URI url, HttpMethod method, ClientHttpResponse response) throws IOException {
            int status = response.getStatusCode().value();
            throw new ModelFailure("MODEL_HTTP_" + status, "Translation provider rejected the request", status == 429 || status >= 500);
        }
    }
}
