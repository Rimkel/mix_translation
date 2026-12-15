package com.mixtranslation.agent.core;

import com.mixtranslation.agent.model.ReplyTargetModel;
import com.mixtranslation.agent.model.MockTranslationModel;
import com.mixtranslation.agent.model.MockReplyTargetModel;
import com.mixtranslation.agent.protocol.Events.*;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicLong;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class OcrSpeakerWorkflowTest {
    private final List<String> translations = new ArrayList<>();
    private final TestFixtures f = new TestFixtures((text, language) -> {
        translations.add(text);
        return TestFixtures.translate(text, language);
    }, 2, 100, (text, context) -> {
        assertEquals(List.of("Mia", "ユキ"), context.stream().map(ReplyTargetModel.ContextMessage::authorHint).toList());
        String id = text.equals("晚安") ? "b" : "a";
        return new ReplyTargetModel.Decision("selected", id, id.equals("b") ? "ja" : "en", List.of(id), List.of(id));
    });

    private Event row(String id, String text) {
        return row("s", id, id, 1, text, null);
    }
    private Event row(String session, String event, String id, int revision, String text, String author) {
        return f.event("chat.observed", event, session, null,
                new ChatObserved(id, revision, text, author, null, "ocr", TestFixtures.TIME, .95, null));
    }

    @Test void simulatorFixtureSupportsTwoRecipientsAndManualDisambiguationWithNoSelfReply() {
        var mock = new TestFixtures(new MockTranslationModel(), 32, 12000, new MockReplyTargetModel());
        mock.process(row("mia", "Mia: I'm going to eat dinner."));
        mock.process(row("yuki", "ユキ: おやすみなさい"));
        assertTrue(mock.workflow.process(row("self", "我: Good night!")).isEmpty());
        var meal = mock.process(mock.draft("meal", "吃完饭再一起玩", null, null));
        assertEquals(new Target("mia", "Mia", "en"), mock.codec.payload(meal, DraftProposed.class).target());
        var night = mock.process(mock.draft("night", "晚安", null, null));
        assertEquals(new Target("yuki", "ユキ", "ja"), mock.codec.payload(night, DraftProposed.class).target());
        var ambiguous = mock.process(mock.draft("choose", "好", null, null));
        var choice = mock.codec.payload(ambiguous, DraftProposed.class);
        assertEquals("needs_selection", choice.status());
        assertNull(choice.translatedText());
        assertEquals(List.of("mia", "yuki"), choice.candidates().stream().map(Target::messageId).toList());
        var selected = mock.process(mock.draft("selected", "好", null, new ExplicitTarget("yuki", null)));
        assertEquals("わかった。", selected.payload().path("translated_text").asText());
    }

    @Test void ownEchoConsumesNeitherModelCallsNorCandidateBudget() {
        f.process(row("a", "Mia: I'm going to eat dinner."));
        f.process(row("b", "ユキ：もう寝ます。おやすみ！"));
        assertEquals("Mia", f.process(f.draft("d1", "吃完饭再一起玩", null, null)).payload().at("/target/author_hint").asText());
        assertTrue(f.workflow.process(row("own", "我: [en] 吃完饭再一起玩")).isEmpty());
        assertTrue(f.workflow.process(row("own2", "我：\t" + "x".repeat(101))).isEmpty());
        assertEquals(3, translations.size());
        var second = f.process(f.draft("d2", "晚安", null, null)).payload();
        assertEquals("ユキ", second.at("/target/author_hint").asText());
        assertEquals("ja", second.at("/target/language").asText());
        assertEquals(4, second.path("context_version").asInt());
        assertEquals(4, translations.size());
        assertEquals(2, f.process(f.draft("d3", "好", null, null)).payload().path("candidates").size());
        assertEquals("TARGET_UNAVAILABLE", f.process(f.draft("d4", "回复", null, new ExplicitTarget("own", "en")))
                .payload().at("/error/code").asText());
        var first = f.repository.snapshot("s", "a", 20, 200).messages().getFirst();
        assertNull(first.observed().authorHint());
        assertEquals("Mia: I'm going to eat dinner.", first.observed().rawText());
    }

    @Test void onlySelfMarkerPlusRecentSameSessionTranslationResolvesAmbiguousLabels() {
        var proposal = f.process(f.draft("d", "你好", null, new ExplicitTarget(null, "en")));
        String translated = proposal.payload().path("translated_text").asText();
        assertEquals(0, f.repository.version("s"));
        f.process(row("other", "foreign", "m", 1, "Me: " + translated, null));
        f.process(row("name", "Mia: " + translated));
        f.process(row("no-author", translated));
        f.process(row("s", "quote", "quote", 1, "我: " + translated, "Alex"));
        f.process(row("unrelated", "You: different"));
        assertTrue(f.workflow.process(row("ambiguous", "You: " + translated)).isEmpty());
        assertEquals(6, translations.size());
    }

    @Test void selfCorrectionSupersedesPreviousMessageWithoutAppearingInLaterContexts() {
        f.process(row("a", "Mia: Hello!"));
        assertTrue(f.workflow.process(row("s", "revision", "a", 2, "我: Hello!", null)).isEmpty());
        f.process(row("s", "back", "a", 3, "Alex: Hello!", null));
        assertEquals("Mia", f.repository.snapshot("s", "a", 2, 100).messages().getFirst().authorHint());
        assertTrue(f.repository.snapshot("s", "revision", 2, 100).messages().isEmpty());
        assertEquals("Alex", f.repository.snapshot("s", null, 2, 100).messages().getFirst().authorHint());
        assertEquals(2, translations.size());
    }

    @Test void ambiguousHintDigestIsBoundedAndSessionLocalAndConfiguredNamesAreExact() {
        var clock = new AtomicLong();
        var repository = new SessionRepository(" 我,Player_2", clock::get);
        var workflow = new Workflow(f.codec, repository, TestFixtures::translate, "zh-CN", 32, 200);
        repository.preview("s", "Ｈｅｌｌｏ！");
        assertTrue(workflow.process(row("other", "foreign", "a", 1, "You: Hello!", null)).isPresent());
        assertTrue(workflow.process(row("first", "You: Hello!")).isEmpty());
        clock.addAndGet(TimeUnit.MINUTES.toNanos(2));
        assertTrue(workflow.process(row("expired", "You: Hello!")).isPresent());
        for (int i = 0; i < 17; i++) repository.preview("s", "X" + i);
        assertTrue(workflow.process(row("evicted", "You: X0")).isPresent());
        assertTrue(workflow.process(row("recent", "You: X16")).isEmpty());
        assertTrue(workflow.process(row("own", "Player_2: Hello!")).isEmpty());
        assertTrue(workflow.process(row("other-player", "Player_20: Hello!")).isPresent());
    }

    @Test void doNotTreatClockUrlsMultilineTextOrFixturesAsOcrNames() {
        for (String value : List.of("03:52 Hello!", "https://example.org", "a\n我: Hello!", "Mia:", "Hello::test")) {
            f.process(row("id-" + translations.size(), value));
            assertNull(f.repository.snapshot("s", null, 1, 100).messages().getFirst().authorHint());
        }
        f.process(f.chat("fixture", "fixture", 1, "我: hello", null));
        assertNull(f.repository.snapshot("s", null, 1, 100).messages().getFirst().authorHint());
    }
}
