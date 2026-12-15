package com.mixtranslation.agent.model;

/** Only safe, predefined messages cross the protocol boundary; never retain provider bodies or keys. */
public final class ModelFailure extends RuntimeException {
    private final String code;
    private final boolean retryable;
    public ModelFailure(String code, String message) { this(code, message, false); }
    public ModelFailure(String code, String message, boolean retryable) {
        super(message);
        this.code = code;
        this.retryable = retryable;
    }
    public String code() { return code; }
    public boolean retryable() { return retryable; }
}
