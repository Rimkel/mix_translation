package com.mixtranslation.agent.model;

import java.time.Duration;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.springframework.ai.chat.messages.AssistantMessage;
import org.springframework.ai.chat.metadata.ChatGenerationMetadata;
import org.springframework.ai.chat.model.ChatModel;
import org.springframework.ai.chat.model.ChatResponse;
import org.springframework.ai.chat.model.Generation;
import org.springframework.ai.chat.prompt.Prompt;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.*;

class DeepSeekTranslationModelTest {
    private static ChatResponse response(String text, String finish) {
        return new ChatResponse(List.of(new Generation(new AssistantMessage(text), ChatGenerationMetadata.builder().finishReason(finish).build())));
    }
    private static DeepSeekTranslationModel adapter(ChatModel chat, int attempts) { return new DeepSeekTranslationModel(chat, Duration.ofSeconds(2), attempts); }
    @Test void acceptsOnlyValidatedJson() {
        ChatModel chat = mock(ChatModel.class);
        when(chat.call(any(Prompt.class))).thenReturn(response("{\"translated_text\":\"你好\",\"detected_source_language\":\"en\"}", "stop"));
        var result = adapter(chat, 1).translate("Hello", "zh-CN");
        assertEquals("你好", result.text());
        assertEquals("en", result.detectedLanguage());
    }
    @Test void rejectsMalformedBlankTruncatedInvalidLanguageAndExtraFields() {
        for (String text : List.of("   ", "not json", "{}", "[]", "null",
            "{\"translated_text\":\"x\",\"detected_source_language\":\"english language\"}",
            "{\"translated_text\":\"x\",\"detected_source_language\":\"en\",\"tool\":\"execute\"}",
            "{\"translated_text\":\"x\",\"detected_source_language\":\"en\"} {}",
            "{\"translated_text\":\"x\",\"translated_text\":\"y\",\"detected_source_language\":\"en\"}")) {
            ChatModel chat = mock(ChatModel.class);
            when(chat.call(any(Prompt.class))).thenReturn(response(text, "stop"));
            assertThrows(ModelFailure.class, () -> adapter(chat, 1).translate("Hello", "zh-CN"), text);
        }
        ChatModel chat = mock(ChatModel.class);
        when(chat.call(any(Prompt.class))).thenReturn(response("{\"translated_text\":\"x\",\"detected_source_language\":\"en\"}", "length"));
        assertEquals("MODEL_TRUNCATED", assertThrows(ModelFailure.class, () -> adapter(chat, 1).translate("Hello", "zh-CN")).code());
    }
    @Test void retriesBlankAtMostOnce() {
        ChatModel chat = mock(ChatModel.class);
        when(chat.call(any(Prompt.class))).thenReturn(response(" ", "stop"));
        assertThrows(ModelFailure.class, () -> adapter(chat, 2).translate("Hello", "zh-CN"));
        verify(chat, times(2)).call(any(Prompt.class));
    }
    @Test void doesNotRetryNonTransientHttpFailure() {
        ChatModel chat = mock(ChatModel.class);
        when(chat.call(any(Prompt.class))).thenThrow(new ModelFailure("MODEL_HTTP_401", "Translation provider rejected the request"));
        assertThrows(ModelFailure.class, () -> adapter(chat, 2).translate("Hello", "zh-CN"));
        verify(chat, times(1)).call(any(Prompt.class));
    }
    @Test void sanitizesUnexpectedProviderExceptions() {
        ChatModel chat = mock(ChatModel.class);
        when(chat.call(any(Prompt.class))).thenThrow(new IllegalStateException("secret-provider-body"));
        ModelFailure failure = assertThrows(ModelFailure.class, () -> adapter(chat, 1).translate("Hello", "zh-CN"));
        assertEquals("MODEL_API_ERROR", failure.code());
        assertFalse(failure.toString().contains("secret-provider-body"));
        assertNull(failure.getCause());
    }
    @Test void timesOutAndInterruptsCall() {
        ChatModel chat = mock(ChatModel.class);
        when(chat.call(any(Prompt.class))).thenAnswer(invocation -> { Thread.sleep(5000); return null; });
        DeepSeekTranslationModel model = new DeepSeekTranslationModel(chat, Duration.ofMillis(25), 1);
        assertTimeoutPreemptively(Duration.ofSeconds(1), () -> assertEquals("MODEL_TIMEOUT",
            assertThrows(ModelFailure.class, () -> model.translate("Hello", "zh-CN")).code()));
    }
    @Test void rejectsUnknownTargetBeforeProviderCall() {
        ChatModel chat = mock(ChatModel.class);
        assertThrows(ModelFailure.class, () -> adapter(chat, 1).translate("Hello", "und"));
        verifyNoInteractions(chat);
    }
}
