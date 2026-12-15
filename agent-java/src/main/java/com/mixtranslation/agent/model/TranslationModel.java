package com.mixtranslation.agent.model;

@FunctionalInterface
public interface TranslationModel {
    Translation translate(String text, String targetLanguage);
    default Translation translate(TranslationRequest request) {
        return translate(request.text(), request.targetLanguage());
    }
    record Translation(String text, String detectedLanguage) {}
}
