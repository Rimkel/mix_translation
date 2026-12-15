import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.io.OutputStreamWriter;
import java.io.PrintWriter;
import java.nio.charset.CodingErrorAction;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.concurrent.TimeUnit;

/**
 * Java 11+ anonymous-process-pipe example. No captured-result file is read.
 * Prefer capture --post-url for the project's existing Java HTTP service.
 * Usage: java RealtimeCaptureClient.java <python> <capture/run.py> <capture args...>
 */
public final class RealtimeCaptureClient {
    private static final PrintWriter OUTPUT = new PrintWriter(
        new OutputStreamWriter(System.out, StandardCharsets.UTF_8), true);

    private static void onEvent(String wireJson) {
        // Production: parse with the existing ProtocolCodec, validate the v1
        // envelope, then submit the whole observation to the context workflow.
        // The model text is payload.raw_text; retain message_id/revision too.
        // This dependency-free transport sample simply forwards each JSONL line.
        OUTPUT.println(wireJson);
        if (OUTPUT.checkError()) throw new IllegalStateException("Event consumer output failed");
    }

    private static void cleanup(Process producer) {
        if (!producer.isAlive()) return;
        // Abnormal host shutdown: clean up only our own child. For a graceful
        // final-frame drain use capture's finite --duration or Python SDK stop.
        producer.destroy();
        try {
            if (!producer.waitFor(5, TimeUnit.SECONDS)) {
                producer.destroyForcibly();
                producer.waitFor(5, TimeUnit.SECONDS);
            }
        } catch (InterruptedException interrupted) {
            producer.destroyForcibly();
            Thread.currentThread().interrupt();
        }
    }

    public static void main(String[] args) throws Exception {
        if (args.length < 3) {
            throw new IllegalArgumentException(
                "Usage: RealtimeCaptureClient <python> <capture/run.py> <capture args...>");
        }
        Process producer = new ProcessBuilder(Arrays.asList(args))
            .redirectError(ProcessBuilder.Redirect.INHERIT)
            .start();
        Thread shutdown = new Thread(() -> cleanup(producer), "capture-child-cleanup");
        Runtime.getRuntime().addShutdownHook(shutdown);
        try (BufferedReader input = new BufferedReader(new InputStreamReader(
                producer.getInputStream(), StandardCharsets.UTF_8.newDecoder()
                    .onMalformedInput(CodingErrorAction.REPORT)
                    .onUnmappableCharacter(CodingErrorAction.REPORT)))) {
            for (String line; (line = input.readLine()) != null;) {
                if (line.isBlank()) throw new IllegalStateException("Blank capture stdout line");
                onEvent(line);
            }
            int code = producer.waitFor();
            if (code != 0) throw new IllegalStateException("Capture failed with exit code " + code);
        } finally {
            cleanup(producer);
            try {
                Runtime.getRuntime().removeShutdownHook(shutdown);
            } catch (IllegalStateException shutdownInProgress) {
                // The hook is already responsible for its own child.
            }
        }
    }
}
