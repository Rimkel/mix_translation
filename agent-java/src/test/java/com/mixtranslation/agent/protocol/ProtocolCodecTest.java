package com.mixtranslation.agent.protocol;

import com.fasterxml.jackson.databind.node.ObjectNode;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;

import static org.junit.jupiter.api.Assertions.*;

/** Contract tests use checked-in wire JSON, independently of workflow DTO construction. */
class ProtocolCodecTest {
    private final ProtocolCodec codec = new ProtocolCodec();
    private final Path examples = Path.of("..", "contracts", "v1", "examples");

    private List<String> lines(String filename) throws Exception {
        return Files.readAllLines(examples.resolve(filename), StandardCharsets.UTF_8);
    }

    private ObjectNode example(String type, String status) throws Exception {
        for (String file : List.of("replay-input.jsonl", "output-events.jsonl")) {
            for (String line : lines(file)) {
                var row = (ObjectNode) codec.mapper().readTree(line);
                if (row.path("type").asText().equals(type)
                        && (status == null || row.path("payload").path("status").asText().equals(status))) {
                    return row;
                }
            }
        }
        throw new AssertionError("Missing contract fixture: " + type + " / " + status);
    }

    private ObjectNode payload(ObjectNode event) { return (ObjectNode) event.get("payload"); }
    private void reject(ObjectNode event) {
        assertThrows(IllegalArgumentException.class, () -> codec.read(event.toString()));
    }

    @Test
    void everyPublishedExamplePassesSchemaAndLosslessWireRoundTrip() throws Exception {
        int count = 0;
        try (var files = Files.list(examples)) {
            for (Path path : files.filter(p -> p.toString().endsWith(".jsonl")).sorted().toList()) {
                byte[] bytes = Files.readAllBytes(path);
                assertFalse(bytes.length >= 3 && bytes[0] == (byte) 0xef
                        && bytes[1] == (byte) 0xbb && bytes[2] == (byte) 0xbf, "BOM: " + path);
                for (String line : Files.readAllLines(path, StandardCharsets.UTF_8)) {
                    assertFalse(line.isBlank());
                    var original = codec.read(line);
                    var serialized = codec.write(original);
                    assertFalse(serialized.contains("\n"), "JSONL output must stay on one line");
                    assertEquals(original, codec.read(serialized));
                    assertEquals(codec.mapper().readTree(line), codec.mapper().readTree(serialized));
                    count++;
                }
            }
        }
        assertEquals(21, count, "Update expectation deliberately when adding published fixtures");
    }

    @ParameterizedTest
    @ValueSource(strings = {"schema_version", "type", "event_id", "session_id", "created_at", "request_id", "payload"})
    void missingRequiredEnvelopeFieldIsRejected(String key) throws Exception {
        var event = example("chat.observed", null);
        event.remove(key);
        reject(event);
    }

    @ParameterizedTest
    @ValueSource(strings = {"draft.requested", "draft.proposed", "draft.result"})
    void draftEventsRequireNonNullRequestId(String type) throws Exception {
        var event = example(type, null);
        event.putNull("request_id");
        reject(event);
        event.put("request_id", "  ");
        reject(event);
    }

    @Test
    void chatEventsRequireNullRequestId() throws Exception {
        for (String type : List.of("chat.observed", "chat.translated")) {
            var event = example(type, null);
            event.put("request_id", "unrelated-request");
            reject(event);
        }
    }

    @ParameterizedTest
    @ValueSource(strings = {"2026-02-30T12:00:00Z", "2026-10-31T12:00:00", "2026-10-31", "not-a-date"})
    void invalidOrTimezoneFreeTimestampsAreRejected(String value) throws Exception {
        var event = example("chat.observed", null);
        event.put("created_at", value);
        reject(event);
        event = example("chat.observed", null);
        payload(event).put("captured_at", value);
        reject(event);
    }

    @Test
    void unknownFieldsAreRejectedAndMetadataRemainsAnOpaqueObject() throws Exception {
        var event = example("chat.observed", null);
        event.put("debug", "unknown envelope field");
        reject(event);
        event = example("chat.observed", null);
        payload(event).put("debug", "must be nested in metadata");
        reject(event);
        event = example("chat.observed", null);
        payload(event).putNull("metadata");
        reject(event);
        payload(event).putObject("metadata").put("language", "opaque_debug_value")
                .put("trace_id", "trace-1").put("confidence", 0.99);
        String encoded = event.toString();
        assertDoesNotThrow(() -> codec.read(encoded));
        assertEquals(event, codec.mapper().readTree(codec.write(codec.read(encoded))));
    }

    @ParameterizedTest
    @ValueSource(strings = {"", " ", "\t\r\n"})
    void readyMustContainUsableTranslation(String text) throws Exception {
        for (String type : List.of("chat.translated", "draft.proposed")) {
            var event = example(type, "ready");
            payload(event).put("translated_text", text);
            reject(event);
        }
    }

    @ParameterizedTest
    @ValueSource(strings = {"zh_CN", "en-a", "en--US", " en", "english!"})
    void malformedLanguageTagsAreRejected(String tag) throws Exception {
        var event = example("draft.requested", null);
        payload(event).put("native_language", tag);
        reject(event);
        assertFalse(ProtocolCodec.validLanguage(tag));
    }

    @Test
    void readyTargetRequiresKnownLanguageAndAmbiguityCannotCarryTranslation() throws Exception {
        var event = example("draft.proposed", "ready");
        ((ObjectNode) payload(event).get("target")).put("language", "und");
        reject(event);
        event = example("draft.proposed", "needs_selection");
        payload(event).put("translated_text", "This must not be auto-applied.");
        reject(event);
        event = example("draft.proposed", "needs_selection");
        payload(event).remove("candidates");
        reject(event);
        event = example("draft.proposed", "failed");
        payload(event).remove("error");
        reject(event);
    }

    @Test
    void malformedNumbersHashesAndUnknownVersionsAreRejected() throws Exception {
        var event = example("chat.observed", null);
        payload(event).put("revision", 0);
        reject(event);
        payload(event).put("revision", 1.5);
        reject(event);
        payload(event).put("revision", 1);
        payload(event).put("ocr_confidence", 1.1);
        reject(event);
        event = example("draft.requested", null);
        payload(event).put("original_text_sha256", "not-a-sha256");
        reject(event);
        event = example("chat.observed", null);
        event.put("schema_version", "2.0");
        reject(event);
    }

    @Test
    void duplicateJsonKeysTruncatedObjectsAndTrailingObjectsAreRejected() throws Exception {
        String line = example("chat.observed", null).toString();
        assertThrows(IllegalArgumentException.class, () -> codec.read(line + " {}"));
        assertThrows(IllegalArgumentException.class, () -> codec.read(line.substring(0, line.length() - 1)));
        assertThrows(IllegalArgumentException.class, () -> codec.read(line.replace("\"schema_version\":\"1.0\"",
                "\"schema_version\":\"1.0\",\"schema_version\":\"1.0\"")));
    }
}
