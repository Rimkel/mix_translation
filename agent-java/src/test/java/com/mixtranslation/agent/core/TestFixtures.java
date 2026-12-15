package com.mixtranslation.agent.core;

import com.fasterxml.jackson.databind.node.ObjectNode;
import com.mixtranslation.agent.model.TranslationModel;
import com.mixtranslation.agent.model.ReplyTargetModel;
import com.mixtranslation.agent.protocol.Events.*;
import com.mixtranslation.agent.protocol.ProtocolCodec;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.HexFormat;

final class TestFixtures {
    static final String TIME = "2026-10-31T12:00:00+08:00";
    final ProtocolCodec codec = new ProtocolCodec();
    final SessionRepository repository = new SessionRepository();
    final Workflow workflow;
    TestFixtures() { this(TestFixtures::translate, 50, 12000); }
    TestFixtures(TranslationModel model, int maxMessages, int maxChars) {
        workflow = new Workflow(codec, repository, model, "zh-CN", maxMessages, maxChars);
    }
    TestFixtures(TranslationModel model, int maxMessages, int maxChars, ReplyTargetModel targetModel) {
        workflow = new Workflow(codec, repository, model, "zh-CN", maxMessages, maxChars, targetModel);
    }
    static TranslationModel.Translation translate(String text, String target) {
        String detected = text.matches("(?s).*[\\u3040-\\u30ff].*") ? "ja"
                : text.matches("(?s).*[\\u4e00-\\u9fff].*") ? "zh-CN" : "en";
        return new TranslationModel.Translation("[" + target + "] " + text, detected);
    }
    static String hash(String text) {
        try { return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.UTF_8))); }
        catch (Exception e) { throw new AssertionError(e); }
    }
    Event event(String type, String id, String session, String requestId, Object body) {
        ObjectNode payload = codec.tree(body).deepCopy();
        if (payload.has("metadata") && payload.get("metadata").isNull()) payload.remove("metadata");
        Event event = new Event("1.0", type, id, session, TIME, requestId, payload);
        try { return codec.read(codec.mapper().writeValueAsString(event)); }
        catch (Exception e) { throw new AssertionError(e); }
    }
    Event chat(String id, String message, int revision, String text, String author) {
        return chat("s", id, message, revision, text, author);
    }
    Event chat(String session, String id, String message, int revision, String text, String author) {
        return event("chat.observed", id, session, null,
                new ChatObserved(message, revision, text, author, null, "fixture", TIME, null, null));
    }
    Event draft(String id, String text, String cutoff, ExplicitTarget target) {
        return draft("s", id, "draft-1", 1, text, hash(text), cutoff, target);
    }
    Event draft(String session, String id, String draftId, int version, String text, String hash,
                String cutoff, ExplicitTarget target) {
        return event("draft.requested", id, session, "request-" + id,
                new DraftRequested(draftId, version, text, hash, "zh-CN", cutoff, target, null));
    }
    Event process(Event event) {
        Event output = workflow.process(event).orElseThrow();
        // Validate each response against the shared wire schema, including status conditions.
        return codec.read(codec.write(output));
    }
    void mealAndShower() {
        process(chat("e1", "m1", 1, "I am going to eat dinner.", "A"));
        process(chat("e2", "m2", 1, "シャワーを浴びてきます。", "B"));
    }
}
