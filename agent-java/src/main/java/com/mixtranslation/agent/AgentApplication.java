package com.mixtranslation.agent;

import com.mixtranslation.agent.core.*;
import com.mixtranslation.agent.glossary.GameGlossary;
import com.mixtranslation.agent.model.TranslationModel;
import com.mixtranslation.agent.model.ReplyTargetModel;
import com.mixtranslation.agent.protocol.ProtocolCodec;
import com.mixtranslation.agent.transport.LocalEventServer;
import org.springframework.boot.*;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.context.ConfigurableApplicationContext;
import org.springframework.core.env.Environment;
import java.io.*;
import java.nio.charset.*;
import java.nio.file.*;
import java.util.*;

@SpringBootApplication
public class AgentApplication {
    public static void main(String[] args) {
        int exit = run(args);
        if (exit != 0) System.exit(exit);
    }
    static int run(String[] args) {
        // Only allow safe diagnostics. SDK exceptions may contain request bodies or credentials.
        try (ConfigurableApplicationContext context = SpringApplication.run(AgentApplication.class, args)) {
            var options = new DefaultApplicationArguments(args);
            String input = option(options, "input", null);
            String output = option(options, "output", null);
            boolean demo = options.containsOption("demo");
            boolean serve = options.containsOption("serve");
            if (serve ? (input != null || output != null || demo) : ((input == null && !demo) || (input != null && demo))) {
                System.err.println("Usage: java -jar agent-java-0.1.0.jar (--serve [--port=8765] | --input=<JSONL file|-> | --demo) [--output=<JSONL file|->]");
                return 2;
            }
            if (output != null && !output.equals("-") && !demo && !input.equals("-")) {
                Path inPath = Path.of(input).toAbsolutePath().normalize();
                Path outPath = Path.of(output).toAbsolutePath().normalize();
                if (inPath.equals(outPath) || (Files.exists(outPath) && Files.isSameFile(inPath, outPath)))
                    throw new IllegalArgumentException("Input and output must differ");
            }
            Environment env = context.getEnvironment();
            var codec = new ProtocolCodec();
            var repository = new SessionRepository(env.getProperty("agent.ocr.self-authors", "我"));
            var workflow = new Workflow(codec, repository, context.getBean(TranslationModel.class),
                    env.getProperty("agent.native-language", "zh-CN"),
                    env.getProperty("agent.context.max-messages", Integer.class, 32),
                    env.getProperty("agent.context.max-chars", Integer.class, 12000), context.getBean(ReplyTargetModel.class),
                    env.getProperty("agent.glossary.enabled", Boolean.class, true) ? GameGlossary.defaults() : GameGlossary.empty(),
                    env.getProperty("agent.ocr.enabled", Boolean.class, true));
            if (serve) {
                int chatParallelism = env.getProperty("agent.scheduler.chat-parallelism", Integer.class, 3);
                try (var server = new LocalEventServer(Integer.parseInt(option(options, "port", "8765")),
                        codec, workflow, 512, chatParallelism)) {
                    server.start();
                    Thread shutdown = new Thread(server::close, "agent-http-shutdown");
                    Runtime.getRuntime().addShutdownHook(shutdown);
                    System.err.println("Local event service listening at http://127.0.0.1:" + server.port());
                    try {
                        String ready = option(options, "ready-file", null);
                        if (ready != null) {
                            Path target = Path.of(ready).toAbsolutePath().normalize();
                            Files.createDirectories(target.getParent());
                            Path temporary = Files.createTempFile(target.getParent(), ".agent-ready-", ".json");
                            try {
                                Files.write(temporary, codec.mapper().writeValueAsBytes(Map.of(
                                        "url", "http://127.0.0.1:" + server.port(), "port", server.port(),
                                        "pid", ProcessHandle.current().pid(), "instance_id", server.instanceId())));
                                try { Files.move(temporary, target, StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING); }
                                catch (AtomicMoveNotSupportedException e) { Files.move(temporary, target, StandardCopyOption.REPLACE_EXISTING); }
                            } finally { Files.deleteIfExists(temporary); }
                        }
                        server.awaitClose();
                    }
                    finally {
                        try { Runtime.getRuntime().removeShutdownHook(shutdown); }
                        catch (IllegalStateException ignored) { /* JVM shutdown already in progress. */ }
                    }
                }
                return 0;
            }
            var decoder = StandardCharsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPORT).onUnmappableCharacter(CodingErrorAction.REPORT);
            InputStream source = demo ? AgentApplication.class.getResourceAsStream("/examples/replay-input.jsonl") :
                    input.equals("-") ? System.in : Files.newInputStream(Path.of(input));
            try (var reader = new BufferedReader(new InputStreamReader(source, decoder));
                 var writer = new BufferedWriter(new OutputStreamWriter(output == null || output.equals("-") ? System.out :
                         Files.newOutputStream(Path.of(output)), StandardCharsets.UTF_8))) {
                long lineNumber = 0;
                String line;
                while ((line = boundedLine(reader)) != null) {
                    lineNumber++;
                    try {
                        if (line.isBlank() || line.charAt(0) == '\uFEFF') throw new IllegalArgumentException();
                        var event = codec.read(line);
                        if (demo) {
                            event = new com.mixtranslation.agent.protocol.Events.Event(event.schemaVersion(), event.type(), event.eventId(),
                                    env.getProperty("agent.session-id", "demo-001"), event.createdAt(), event.requestId(), event.payload());
                            event = codec.read(codec.write(event));
                        }
                        var result = workflow.process(event);
                        if (result.isPresent()) { writer.write(codec.write(result.get())); writer.write('\n'); writer.flush(); }
                    } catch (Exception e) {
                        System.err.println("Replay stopped: invalid input or output at line " + lineNumber + ". No raw content logged.");
                        return 2;
                    }
                }
            }
            return 0;
        } catch (Exception e) {
            System.err.println("Agent could not start or read/write. Check paths, configuration, port and UTF-8 encoding.");
            return 2;
        }
    }
    private static String option(ApplicationArguments args, String key, String fallback) {
        var values = args.getOptionValues(key);
        return values == null || values.isEmpty() ? fallback : values.getFirst();
    }
    private static String boundedLine(Reader reader) throws IOException {
        StringBuilder line = new StringBuilder();
        int ch;
        while ((ch = reader.read()) != -1) {
            if (ch == '\n') break;
            if (line.length() >= 1048576) throw new IOException("Line limit exceeded");
            line.append((char) ch);
        }
        if (ch == -1 && line.isEmpty()) return null;
        if (!line.isEmpty() && line.charAt(line.length() - 1) == '\r') line.setLength(line.length() - 1);
        return line.toString();
    }
}
