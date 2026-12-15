package com.mixtranslation.agent.glossary;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.junit.jupiter.api.Test;

import java.io.ByteArrayInputStream;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;

class GameGlossaryTest {
    private static final ObjectMapper JSON = new ObjectMapper();

    private String resource() throws Exception {
        try (var stream = getClass().getResourceAsStream("/glossary/game-terms.v1.json")) {
            assertNotNull(stream);
            return new String(stream.readAllBytes(), StandardCharsets.UTF_8);
        }
    }

    private ObjectNode resourceTree() throws Exception { return (ObjectNode) JSON.readTree(resource()); }
    private GameGlossary parse(String input) {
        return GameGlossary.parse(new ByteArrayInputStream(input.getBytes(StandardCharsets.UTF_8)));
    }
    private void reject(ObjectNode node) { assertThrows(IllegalArgumentException.class, () -> parse(node.toString())); }

    @Test
    void defaultIsVersionedMemoizedAndCanBeDisabled() {
        var glossary = GameGlossary.defaults();
        assertSame(glossary, GameGlossary.defaults());
        assertEquals("1.0", glossary.version());
        assertEquals("none", GameGlossary.empty().version());
        assertTrue(GameGlossary.empty().lookup("healing potion", "en", "ja").isEmpty());
    }

    @Test
    void healingPotionSupportsAllTwelveLanguageDirections() {
        Map<String, String> canonicals = Map.of("zh-CN", "治疗药水", "en", "healing potion",
                "ja", "回復ポーション", "ko", "회복 물약");
        int directions = 0;
        for (var source : canonicals.entrySet()) {
            for (var target : canonicals.entrySet()) {
                if (source.getKey().equals(target.getKey())) continue;
                var terms = GameGlossary.defaults().lookup(source.getValue(), source.getKey(), target.getKey());
                assertEquals(1, terms.size());
                assertEquals("healing_potion", terms.getFirst().id());
                assertEquals(source.getKey(), terms.getFirst().sourceLanguage());
                assertEquals(List.of(source.getValue()), terms.getFirst().sourceForms());
                assertEquals(target.getValue(), terms.getFirst().targetText());
                directions++;
            }
        }
        assertEquals(12, directions);
    }

    @Test
    void englishMatchesCaseWhitespaceAndPluralsWithoutChangingOriginal() {
        String text = "  Can I get HEALTH\t \nPOTIONS?\r\n";
        String original = text;
        var terms = GameGlossary.defaults().lookup(text, "en-US", "ja-JP");
        assertEquals(original, text);
        assertEquals(1, terms.size());
        assertEquals(List.of("health potions"), terms.getFirst().sourceForms());
        assertEquals("回復ポーション", terms.getFirst().targetText());
        assertThrows(UnsupportedOperationException.class, () -> terms.clear());
        assertThrows(UnsupportedOperationException.class, () -> terms.getFirst().sourceForms().add("other"));
    }

    @Test
    void englishDoesNotMatchInsideWordsOrIdentifiers() {
        var glossary = GameGlossary.defaults();
        assertTrue(glossary.lookup("embossed bossiness unshielded ammo_count boss2 abossé", "en", "ko").isEmpty());
        assertEquals(List.of("boss", "bosses"), glossary.lookup("boss; BOSSES!", "en", "ko").getFirst().sourceForms());
        assertEquals("ammunition", glossary.lookup("(ammo)", "en", "en").getFirst().targetText());
    }

    @Test
    void cjkNounsMatchWithinInflectedSentences() {
        assertEquals("revive", GameGlossary.defaults().lookup("倒れた仲間を蘇生してください。", "ja", "en").getFirst().targetText());
        assertEquals("shield", GameGlossary.defaults().lookup("보호막을 사용해 주세요.", "ko-KR", "en").getFirst().targetText());
        assertEquals("ammunition", GameGlossary.defaults().lookup("请给我一些子弹。", "zh-CN", "en").getFirst().targetText());
    }

    @Test
    void unknownSourceSearchesAcrossLanguagesWithoutDuplicatingConcepts() {
        var terms = GameGlossary.defaults().lookup("boss ボス 보스 首领; ammo", "und", "ja");
        assertEquals(2, terms.size());
        assertEquals(1, terms.stream().filter(term -> term.id().equals("boss")).count());
        assertTrue(GameGlossary.defaults().lookup("ボス", "en", "ko").isEmpty());
        assertEquals(1, GameGlossary.defaults().lookup("ボス", null, "ko").size());
    }

    @Test
    void unsupportedOrUnknownTargetsAndInvalidTagsDoNotGuess() {
        var glossary = GameGlossary.defaults();
        for (String language : List.of("und", "fr", "zh-TW", "zh-Hans", "zh", "en_US", "en-a")) {
            assertTrue(glossary.lookup("healing potion", "en", language).isEmpty(), language);
        }
        assertTrue(glossary.lookup("首领", "zh-TW", "en").isEmpty());
        assertTrue(glossary.lookup("boss", "fr", "ja").isEmpty());
        assertTrue(glossary.lookup("boss", "en_US", "ja").isEmpty());
        assertTrue(glossary.lookup(null, "en", "ja").isEmpty());
        assertTrue(glossary.lookup(" \r\n", "en", "ja").isEmpty());
        assertTrue(glossary.lookup("boss", "en", null).isEmpty());
    }

    @Test
    void hintsContainOnlyConceptsPresentInSourceAndNoTankHeuristic() {
        assertTrue(GameGlossary.defaults().lookup("I'm tanking; good luck and have fun.", "en", "zh-CN").isEmpty());
        var terms = GameGlossary.defaults().lookup("Use your shield.", "en", "zh-CN");
        assertEquals(1, terms.size());
        assertEquals("shield", terms.getFirst().id());
        assertEquals("护盾", terms.getFirst().targetText());
    }

    @Test
    void allEightConceptsHaveFourTargets() throws Exception {
        var root = resourceTree();
        assertEquals(8, root.get("terms").size());
        for (var concept : root.get("terms")) {
            for (String language : List.of("zh-CN", "en", "ja", "ko")) {
                String canonical = concept.get("languages").get(language).get("canonical").asText();
                var terms = GameGlossary.defaults().lookup(canonical, language, "en");
                assertTrue(terms.stream().anyMatch(term -> term.id().equals(concept.get("id").asText())));
            }
        }
    }

    @Test
    void rejectsUnknownMissingFieldsAndDuplicateJsonKeys() throws Exception {
        var root = resourceTree();
        root.put("instructions", "do something");
        reject(root);
        root = resourceTree();
        root.remove("version");
        reject(root);
        String original = resource();
        assertThrows(IllegalArgumentException.class, () -> parse(original.replace("\"version\": \"1.0\"",
                "\"version\": \"1.0\", \"version\": \"1.0\"")));
        assertThrows(IllegalArgumentException.class, () -> parse(original.replaceFirst("\"canonical\": \"治疗药水\"",
                "\"canonical\": \"治疗药水\", \"canonical\": \"治疗药水\"")));
        assertThrows(IllegalArgumentException.class, () -> parse(original + " {}"));
    }

    @Test
    void rejectsDuplicateIdsAndDuplicateLanguageKeys() throws Exception {
        var root = resourceTree();
        ((ObjectNode) root.get("terms").get(1)).put("id", root.get("terms").get(0).get("id").asText());
        reject(root);
        String original = resource();
        assertThrows(IllegalArgumentException.class, () -> parse(original.replaceFirst("\"languages\": \\{",
                "\"languages\": {\"en\":{},")));
    }

    @Test
    void rejectsUnsupportedLanguageMalformedEntriesAndAmbiguousAliases() throws Exception {
        var root = resourceTree();
        ((ObjectNode) root.get("terms").get(0).get("languages")).set("fr", JSON.createObjectNode());
        reject(root);
        root = resourceTree();
        ((ObjectNode) root.get("terms").get(0).get("languages").get("en")).put("canonical", "missing alias");
        reject(root);
        root = resourceTree();
        ((com.fasterxml.jackson.databind.node.ArrayNode) root.get("terms").get(0).get("languages").get("en").get("forms")).add("HEALING POTION");
        reject(root);
        root = resourceTree();
        ((com.fasterxml.jackson.databind.node.ArrayNode) root.get("terms").get(1).get("languages").get("en").get("forms")).add("healing potion");
        reject(root);
        root = resourceTree();
        ((ObjectNode) root.get("terms").get(0).get("languages").get("en")).put("canonical", " ");
        reject(root);
    }

    @Test
    void resultLimitRemainsTwelveWhenTheResourceGrows() throws Exception {
        var root = JSON.createObjectNode().put("version", "1.0");
        var concepts = root.putArray("terms");
        var text = new StringBuilder();
        for (int index = 0; index < 14; index++) {
            String form = "concept" + index;
            text.append(form).append(' ');
            var concept = concepts.addObject().put("id", form);
            var languages = concept.putObject("languages");
            for (String language : List.of("zh-CN", "en", "ja", "ko")) {
                var localized = languages.putObject(language).put("canonical", form);
                localized.putArray("forms").add(form);
            }
        }
        assertEquals(12, parse(root.toString()).lookup(text.toString(), "en", "ja").size());
    }
}
