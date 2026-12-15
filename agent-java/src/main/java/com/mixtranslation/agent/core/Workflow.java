package com.mixtranslation.agent.core;

import com.mixtranslation.agent.model.TranslationModel;
import com.mixtranslation.agent.model.TranslationRequest;
import com.mixtranslation.agent.glossary.GameGlossary;
import com.mixtranslation.agent.input.OcrInputProcessor;
import com.mixtranslation.agent.input.OcrInputProcessor.PreparedInput;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.mixtranslation.agent.model.ReplyTargetModel;
import com.mixtranslation.agent.model.MockReplyTargetModel;
import com.mixtranslation.agent.protocol.Events;
import com.mixtranslation.agent.protocol.Events.*;
import com.mixtranslation.agent.protocol.ProtocolCodec;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.OffsetDateTime;
import java.util.*;
import java.util.function.Supplier;

/** Admit facts and freeze context in input order. No provider call holds the repository lock. */
public final class Workflow {
    public static final String QUICK_PREFIX = "quick-";
    private static final Set<String> QUICK_LANGUAGES = Set.of("en", "ja", "ko");
    private static final SessionRepository.Snapshot NO_CONTEXT = new SessionRepository.Snapshot(0, List.of());
    private final ProtocolCodec codec;
    private final SessionRepository repository;
    private final TranslationModel model;
    private final TargetResolver resolver;
    private final String nativeLanguage;
    private final int maxMessages;
    private final int maxChars;
    private final GameGlossary glossary;
    private final OcrInputProcessor inputProcessor = new OcrInputProcessor();
    private final boolean ocrProcessingEnabled;
    /** Compatibility for offline fixtures only; production callers must inject both model adapters. */
    @Deprecated
    public Workflow(ProtocolCodec codec, SessionRepository repository, TranslationModel model,
                    String nativeLanguage, int maxMessages, int maxChars) {
        this(codec, repository, model, nativeLanguage, maxMessages, maxChars, new MockReplyTargetModel());
    }
    public Workflow(ProtocolCodec codec, SessionRepository repository, TranslationModel model,
                    String nativeLanguage, int maxMessages, int maxChars, ReplyTargetModel replyTargetModel) {
        this(codec, repository, model, nativeLanguage, maxMessages, maxChars, replyTargetModel, GameGlossary.defaults());
    }
    public Workflow(ProtocolCodec codec, SessionRepository repository, TranslationModel model,
                    String nativeLanguage, int maxMessages, int maxChars, ReplyTargetModel replyTargetModel, GameGlossary glossary) {
        this(codec, repository, model, nativeLanguage, maxMessages, maxChars, replyTargetModel, glossary, true);
    }
    public Workflow(ProtocolCodec codec, SessionRepository repository, TranslationModel model,
                    String nativeLanguage, int maxMessages, int maxChars, ReplyTargetModel replyTargetModel,
                    GameGlossary glossary, boolean ocrProcessingEnabled) {
        if (!ProtocolCodec.validLanguage(nativeLanguage) || nativeLanguage.split("-")[0].equalsIgnoreCase("und")
                || maxMessages < 1 || maxChars < 1) throw new IllegalArgumentException("Invalid workflow configuration");
        this.codec = codec; this.repository = repository; this.model = model;
        this.resolver = new TargetResolver(replyTargetModel);
        this.nativeLanguage = nativeLanguage; this.maxMessages = maxMessages; this.maxChars = maxChars;
        this.glossary = Objects.requireNonNull(glossary);
        this.ocrProcessingEnabled = ocrProcessingEnabled;
    }
    public Optional<Event> process(Event event) {
        return prepare(List.of(event)).getFirst().get();
    }

    public static final class Conflict extends IllegalArgumentException {
        public Conflict() { super("Conflicting event_id"); }
    }

    /**
     * For the HTTP scheduler. Decode the entire request before claiming any IDs,
     * including numeric fields that may be legal JSON but exceed Java int range.
     * The caller owns scheduling each returned operation exactly once.
     */
    public List<Supplier<Optional<Event>>> prepare(List<Event> inputs) {
        var payloads = inputs.stream().map(event -> switch (event.type()) {
            case "chat.observed" -> codec.payload(event, ChatObserved.class);
            case "draft.requested" -> codec.payload(event, DraftRequested.class);
            case "draft.result" -> codec.payload(event, DraftResult.class);
            default -> throw new IllegalArgumentException("Only input events may enter the workflow");
        }).toList();
        synchronized (repository) {
            var unique = new HashMap<String, Event>();
            for (Event event : inputs) {
                if (!event.sessionId().equals(inputs.getFirst().sessionId()))
                    throw new IllegalArgumentException("Mixed sessions");
                if (event.sessionId().startsWith(QUICK_PREFIX) && "chat.observed".equals(event.type()))
                    throw new IllegalArgumentException("Quick sessions cannot import observations");
                Event previous = unique.putIfAbsent(event.eventId(), event);
                if (previous != null && !previous.equals(event)) throw new Conflict();
                try { repository.checkConflict(event); }
                catch (IllegalArgumentException e) { throw new Conflict(); }
            }
            List<Supplier<Optional<Event>>> work = new ArrayList<>(inputs.size());
            for (int i = 0; i < inputs.size(); i++) {
                Event event = inputs.get(i);
                if (!repository.first(event)) {
                    work.add(Optional::empty);
                    continue;
                }
                work.add(switch (payloads.get(i)) {
                    case ChatObserved chat -> prepareObservation(event, chat);
                    case DraftRequested draft -> prepareDraft(event, draft);
                    case DraftResult result -> {
                        repository.result(event.sessionId(), result);
                        yield Optional::empty;
                    }
                    default -> throw new IllegalArgumentException("Unexpected payload");
                });
            }
            return work;
        }
    }
    private Supplier<Optional<Event>> prepareObservation(Event event, ChatObserved input) {
        var prior = repository.snapshot(event.sessionId(), null, maxMessages, maxChars);
        if (!repository.observe(event, input)) return Optional::empty;
        var prepared = ocrProcessingEnabled ? inputProcessor.prepare(input) : PreparedInput.unchanged(input.rawText());
        if (repository.prepared(event, input, prepared)) return Optional::empty;
        return repository.retain(event, () -> observed(event, input, prepared, prior));
    }
    private Optional<Event> observed(Event event, ChatObserved input, PreparedInput prepared,
                                     SessionRepository.Snapshot prior) {
        Event result;
        if (!prepared.usable()) {
            result = output(event, "chat.translated", new ChatTranslated(input.messageId(), input.revision(), null,
                    nativeLanguage, "und", "failed", new Events.Error(prepared.errorCode(), "识别文字为空或无法读取，请重新识别。")));
            return Optional.of(inputAudit(result, input, prepared));
        }
        try {
            var translation = model.translate(new TranslationRequest(prepared.text(), nativeLanguage, "und", "observed",
                    prior.version(), null, TranslationContextBuilder.observed(prior, input), glossary.version(),
                    glossary.lookup(prepared.text(), "und", nativeLanguage)));
            validate(translation);
            repository.completeLanguage(event, input, translation.detectedLanguage());
            result = output(event, "chat.translated", new ChatTranslated(input.messageId(), input.revision(),
                    translation.text(), nativeLanguage, translation.detectedLanguage(), "ready", null));
        } catch (Exception e) {
            result = output(event, "chat.translated", new ChatTranslated(input.messageId(), input.revision(),
                    null, nativeLanguage, "und", "failed", new Events.Error("MODEL_ERROR", "翻译服务暂不可用，请重试。")));
        }
        return Optional.of(inputAudit(result, input, prepared));
    }
    private Supplier<Optional<Event>> prepareDraft(Event event, DraftRequested input) {
        // A null v1 cutoff normally means "latest". Never look up a chat snapshot
        // for the reserved quick session, even when sharing one model process.
        if (event.sessionId().startsWith(QUICK_PREFIX))
            return repository.retain(event, () -> Optional.of(requested(event, input, NO_CONTEXT)));
        try {
            var snapshot = repository.snapshot(event.sessionId(), input.contextCutoff(), maxMessages, maxChars);
            return repository.retain(event, () -> Optional.of(requested(event, input, snapshot)));
        } catch (IllegalArgumentException e) {
            long version = repository.version(event.sessionId());
            return () -> Optional.of(failed(event, input, version, "UNKNOWN_CONTEXT",
                    "此会话中没有可用的指定快照，请重新预览。"));
        }
    }
    private Event requested(Event event, DraftRequested input, SessionRepository.Snapshot snapshot) {
        long version = snapshot.version();
        if (!sha256(input.originalText()).equals(input.originalTextSha256()))
            return failed(event, input, version, "HASH_MISMATCH", "草稿校验失败，请重新预览。");
        if (input.originalText().isBlank()) return failed(event, input, version, "EMPTY_DRAFT", "请先输入草稿。");
        boolean quick = event.sessionId().startsWith(QUICK_PREFIX);
        if (quick) {
            var choice = input.explicitTarget();
            if (input.contextCutoff() != null)
                return failed(event, input, 0, "UNKNOWN_CONTEXT", "快捷翻译不使用聊天快照。");
            if (choice == null || choice.messageId() != null || choice.language() == null
                    || !QUICK_LANGUAGES.contains(choice.language()))
                return failed(event, input, 0, "TARGET_UNAVAILABLE", "快捷翻译请选择英语、日语或韩语。");
            if (!singleLine(input.originalText()))
                return failed(event, input, 0, "INVALID_DRAFT", "请输入单行草稿。");
        }
        if (input.explicitTarget() != null && input.explicitTarget().messageId() != null
                && snapshot.messages().stream().anyMatch(message ->
                    message.observed().messageId().equals(input.explicitTarget().messageId()) && !message.prepared().usable()))
            return failed(event, input, version, "INPUT_UNUSABLE", "所选消息无法识别，请重新选择。");
        TargetResolver.Resolution resolution;
        try { resolution = resolver.resolve(input, snapshot); }
        catch (IllegalArgumentException e) {
            return failed(event, input, version, "TARGET_UNAVAILABLE", "所选消息已过期，请重新选择。");
        }
        if (resolution.target() == null)
            return output(event, "draft.proposed", new DraftProposed(input.draftId(), input.draftVersion(), input.originalTextSha256(),
                    "needs_selection", null, null, resolution.evidence(), version, resolution.candidates(), null));
        try {
            Target target = resolution.target();
            if (!ProtocolCodec.validLanguage(target.language()) || target.language().split("-")[0].equalsIgnoreCase("und"))
                throw new IllegalArgumentException("Unknown target language");
            var request = quick ? TranslationRequest.simple(input.originalText(), target.language())
                    : new TranslationRequest(input.originalText(), target.language(),
                    input.nativeLanguage(), "draft", version, target.messageId(),
                    TranslationContextBuilder.draft(snapshot, target.messageId(), resolution.evidence()), glossary.version(),
                    // Native language is a hint, not a constraint on mixed-language drafts.
                    glossary.lookup(input.originalText(), "und", target.language()));
            var translation = model.translate(request);
            validate(translation);
            if (quick && !singleLine(translation.text()))
                return failed(event, input, 0, "MODEL_ERROR", "译文含换行或控制字符，请重新预览。");
            if (!quick) repository.preview(event.sessionId(), translation.text());
            return output(event, "draft.proposed", new DraftProposed(input.draftId(), input.draftVersion(), input.originalTextSha256(),
                    "ready", translation.text(), target, resolution.evidence(), version, null, null));
        } catch (Exception e) {
            return failed(event, input, version, "MODEL_ERROR", "翻译服务暂不可用，请重试。");
        }
    }
    private static boolean singleLine(String value) {
        return value.codePoints().noneMatch(c -> Character.isISOControl(c) || c == 0x2028 || c == 0x2029)
                && StandardCharsets.UTF_8.newEncoder().canEncode(value);
    }
    private void validate(TranslationModel.Translation value) {
        if (value == null || value.text() == null || value.text().isBlank() || value.text().length() > 32000
                || !ProtocolCodec.validLanguage(value.detectedLanguage())) throw new IllegalArgumentException("Invalid translation");
    }
    private Event failed(Event event, DraftRequested input, long version, String code, String message) {
        return output(event, "draft.proposed", new DraftProposed(input.draftId(), input.draftVersion(), input.originalTextSha256(),
                "failed", null, null, List.of(), version, null, new Events.Error(code, message)));
    }
    private Event output(Event input, String type, Object payload) {
        return new Event("1.0", type, UUID.randomUUID().toString(), input.sessionId(), OffsetDateTime.now().toString(),
                input.requestId(), codec.tree(payload));
    }
    private Event inputAudit(Event output, ChatObserved original, PreparedInput prepared) {
        if (!ocrProcessingEnabled || !"ocr".equals(original.source())) return output;
        ObjectNode payload = output.payload().deepCopy();
        // Construct this audit from trusted local processing. Never forward caller metadata as a decision.
        ObjectNode audit = payload.putObject("metadata").putObject("input_processing");
        audit.put("version", OcrInputProcessor.VERSION);
        audit.put("status", !prepared.usable() ? "rejected" : prepared.appliedRules().isEmpty() ? "unchanged" : "normalized");
        audit.set("applied_rules", codec.tree(prepared.appliedRules()));
        audit.set("warnings", codec.tree(prepared.warnings()));
        audit.put("original_text_sha256", StandardCharsets.UTF_8.newEncoder().canEncode(original.rawText()) ? sha256(original.rawText()) : null);
        audit.put("effective_text_sha256", prepared.usable() ? sha256(prepared.text()) : null);
        if (prepared.usable() && !prepared.text().equals(original.rawText())) audit.put("effective_text", prepared.text());
        return new Event(output.schemaVersion(), output.type(), output.eventId(), output.sessionId(), output.createdAt(), output.requestId(), payload);
    }
    public static String sha256(String original) {
        try { return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(original.getBytes(StandardCharsets.UTF_8))); }
        catch (java.security.NoSuchAlgorithmException e) { throw new IllegalStateException(e); }
    }
}
