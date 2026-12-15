package com.mixtranslation.agent.protocol;

import com.fasterxml.jackson.core.JsonParser;
import com.fasterxml.jackson.databind.*;
import com.networknt.schema.*;
import java.io.InputStream;
import java.time.OffsetDateTime;
import java.util.Locale;
import java.util.IllformedLocaleException;

public final class ProtocolCodec {
    private final ObjectMapper mapper = new ObjectMapper()
            .setPropertyNamingStrategy(PropertyNamingStrategies.SNAKE_CASE)
            .enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS)
            .enable(JsonParser.Feature.STRICT_DUPLICATE_DETECTION);
    private final JsonSchema schema;
    public ProtocolCodec() {
        try (InputStream in = getClass().getResourceAsStream("/event.schema.json")) {
            if (in == null) throw new IllegalStateException("Missing v1 schema resource");
            schema = JsonSchemaFactory.getInstance(SpecVersion.VersionFlag.V202012).getSchema(in);
        } catch (java.io.IOException e) { throw new IllegalStateException("Cannot load schema"); }
    }
    public ObjectMapper mapper() { return mapper; }
    public Events.Event read(String line) {
        try { return readEvent(mapper.readTree(line)); }
        catch (java.io.IOException e) { throw new IllegalArgumentException("Invalid v1 JSON event"); }
    }
    public Events.Event readEvent(JsonNode node) {
        try {
            validate(node);
            return mapper.treeToValue(node, Events.Event.class);
        } catch (Exception e) { throw new IllegalArgumentException("Invalid v1 JSON event"); }
    }
    public <T> T payload(Events.Event event, Class<T> type) {
        try { return mapper.treeToValue(event.payload(), type); }
        catch (Exception e) { throw new IllegalArgumentException("Invalid event payload"); }
    }
    public JsonNode tree(Object value) { return mapper.valueToTree(value); }
    public String write(Events.Event event) {
        try {
            JsonNode node = tree(event);
            // Optional status-specific fields are absent, while protocol-required nullable fields remain.
            var payload = (com.fasterxml.jackson.databind.node.ObjectNode) node.get("payload");
            for (String key : new String[]{"error", "candidates"})
                if (payload.has(key) && payload.get(key).isNull()) payload.remove(key);
            validate(node);
            return mapper.writeValueAsString(node);
        } catch (Exception e) { throw new IllegalStateException("Invalid output event", e); }
    }
    private void validate(JsonNode node) {
        if (node == null || !schema.validate(node).isEmpty()) throw new IllegalArgumentException("Schema violation");
        OffsetDateTime.parse(node.path("created_at").asText());
        if (node.path("type").asText().equals("chat.observed"))
            OffsetDateTime.parse(node.path("payload").path("captured_at").asText());
        validateLanguages(node);
    }
    private void validateLanguages(JsonNode node) {
        if (node.isObject()) node.fields().forEachRemaining(entry -> {
            if ((entry.getKey().equals("language") || entry.getKey().endsWith("_language"))
                    && entry.getValue().isTextual() && !validLanguage(entry.getValue().asText()))
                throw new IllegalArgumentException("Invalid language tag");
            if (!entry.getKey().equals("metadata")) validateLanguages(entry.getValue());
        });
        else if (node.isArray()) node.forEach(this::validateLanguages);
    }
    public static boolean validLanguage(String tag) {
        if (tag == null || tag.isBlank() || tag.contains("_")) return false;
        try { new Locale.Builder().setLanguageTag(tag).build(); return true; }
        catch (IllformedLocaleException e) { return false; }
    }
}
