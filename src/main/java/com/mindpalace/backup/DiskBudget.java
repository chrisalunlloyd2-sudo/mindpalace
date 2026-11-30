package com.mindpalace.backup;

import java.io.IOException;
import java.nio.file.*;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;

/**
 * DiskBudget — central on-disk budgets + rotation for the game's artifacts
 * (t_f287bbda), so the spinny HDD stays inside its slice.
 *
 * Categories (per-category budgets, overridable via system properties):
 *   chat_logs/chat-*.jsonl     — per-day chat dailies   (count budget)
 *   screenshots/*.png          — default screenshot dir (count budget)
 *   <memory>/evolution/gen-*   — genome json + wav      (byte budget, ~1 MB/gen)
 *   game_console.log           — hard-cap truncate-with-archive (byte cap)
 *
 * ROOT SEMANTICS (important — two different bases):
 *   - chat_logs/, screenshots/ and game_console.log are CWD-relative: the
 *     game's writers (AgentChat.persist, GameEngine.captureScreenshot, the
 *     ops scripts' "> game_console.log") all resolve against the repo root
 *     the jar runs from. Rotation MUST use the same base or it would police
 *     a shadow directory nobody writes to.
 *   - <memory> (evolution/) lives under the session dataRoot
 *     (~/AIGEN_SYS/mindpalace_memory live; a temp dir under --demo — which
 *     never constructs a DiskBudget anyway, see GameEngine wiring).
 *
 * NOT managed here (deliberate, spec disagreements documented):
 *   - telemetry.db: row-level theta-prune on insert (Telemetry.prune, 200k
 *     rows) — already shipped; a row budget, not a byte budget.
 *   - Ollama model blobs: owned by ollama itself, outside the game process;
 *     touched by machine-level maintenance (system_maintenance.py), by design.
 *
 * Rotation semantics (spec-a: never exceeds budget after rotation runs):
 *   - Count budgets: oldest-mtime files deleted until at/below cap.
 *   - Byte budgets: whole-oldest-first deletion until total bytes <= cap. A
 *     category is only ever made SMALLER; if one file alone exceeds the cap
 *     the pass sheds its whole-file target (never partially truncates an
 *     active file) and over-budget until the next pass, when it falls out.
 *   - Never deletes non-target patterns: chat.jsonl legacy backup, evolution
 *     best.json/best.wav rolling champion and control.json are protected.
 *
 * game_console.log (spec-b) is deliberately OUT of the byte-sum math: ops
 *   scripts truncate it on relaunch ("> game_console.log"), i.e. its size
 *   RESETS outside this class's accounting. Accumulating a running total
 *   would drift forever, so budget math always re-reads the CURRENT size
 *   every pass (no accrued totals), then truncates in place past the cap
 *   after archiving a fresh forensic tail.
 *
 * Defender resilience (spec-c): deletes are batched (max N per pass, so a
 *   Defender-scan-stalled file can't wedge the loop), each delete gets
 *   bounded retries with backoff, and anything still locked goes on a
 *   deferred queue retried on the NEXT pass — rotation degrades to "later",
 *   never crashes the hot path.
 *
 * Rotation events are logged (spec-d) via Telemetry AND stdout, batched to
 * one line per category per pass — not one println per file.
 */
public final class DiskBudget {

    // ---- Config: per-category budgets (system-property overridable) ----
    // Defaults are sysprop-initialized; a live instance may retune per-test
    // via setBudgets (only the selftest does — production keeps defaults).

    /** Default chat-*.jsonl dailies kept. Old days fall out the bottom. */
    public static final int DEFAULT_CHAT_LOG_MAX_FILES =
        Integer.getInteger("mindpalace.disk.chatLogMaxFiles", 30);

    /** Default PNG screenshots kept in the default screenshots/ dir. */
    public static final int DEFAULT_SCREENSHOT_MAX_FILES =
        Integer.getInteger("mindpalace.disk.screenshotMaxFiles", 60);

    /** Default evolution archive byte cap (gen-N.json + gen-N.wav, ~1 MB/gen). */
    public static final long DEFAULT_EVOLUTION_MAX_BYTES =
        Long.getLong("mindpalace.disk.evolutionMaxBytes", 200L * 1024 * 1024);

    /** Default hard cap for game_console.log — truncate-with-archive. */
    public static final long DEFAULT_CONSOLE_LOG_MAX_BYTES =
        Long.getLong("mindpalace.disk.consoleLogMaxBytes", 32L * 1024 * 1024);

    /** Batch pacing: max files deleted per category per pass (Defender-soft). */
    public static final int MAX_DELETES_PER_PASS =
        Integer.getInteger("mindpalace.disk.maxDeletesPerPass", 12);

    /** Bounded retry count per file delete (locked/scanned file). */
    public static final int DELETE_RETRIES =
        Integer.getInteger("mindpalace.disk.deleteRetries", 2);

    /** Base backoff (ms) between delete retries. */
    public static final long DELETE_RETRY_BACKOFF_MS =
        Long.getLong("mindpalace.disk.deleteRetryBackoffMs", 200);

    // ---- Roots (set once by GameEngine wiring, live mode only) ----
    private Path chatDir;
    private Path screenshotDir;
    private Path memoryDir;      // contains evolution/
    private Path consoleLog;

    private final Telemetry telemetry;

    /** Live budgets (defaults from the sysprop-backed constants above). */
    private int chatLogMaxFiles = DEFAULT_CHAT_LOG_MAX_FILES;
    private int screenshotMaxFiles = DEFAULT_SCREENSHOT_MAX_FILES;
    private long evolutionMaxBytes = DEFAULT_EVOLUTION_MAX_BYTES;
    private long consoleLogMaxBytes = DEFAULT_CONSOLE_LOG_MAX_BYTES;

    /** Single shared deferred-deletion queue (spec-c: retry later, not crash). */
    private final List<Path> deferred = new ArrayList<>();

    public DiskBudget(Telemetry telemetry) {
        this.telemetry = telemetry;
    }

    /**
     * Retune budgets for a run. Production never calls this (sysprop-backed
     * defaults apply); the selftest uses it to make categories over-budget
     * with trivial amounts of data.
     */
    public void setBudgets(int chatMaxFiles, int shotMaxFiles,
                           long evoMaxBytes, long consoleMaxBytes) {
        this.chatLogMaxFiles = chatMaxFiles;
        this.screenshotMaxFiles = shotMaxFiles;
        this.evolutionMaxBytes = evoMaxBytes;
        this.consoleLogMaxBytes = consoleMaxBytes;
    }

    /**
     * Wire the four roots once at engine init. See class doc for why chat/
     * screenshots/console are CWD-relative while memory is dataRoot-based.
     */
    public void setRoots(Path chatDir, Path screenshotDir, Path memoryDir, Path consoleLog) {
        this.chatDir = chatDir;
        this.screenshotDir = screenshotDir;
        this.memoryDir = memoryDir;
        this.consoleLog = consoleLog;
    }

    /**
     * Run the full rotation pass. Call from the game's periodic housekeeping
     * slot (every ~30s). Each pass only does work when a category is over
     * budget, and deletes are batched per pass, so cadence is cheap.
     * Returns the number of artifacts deleted/truncated this pass (0 = fully
     * at budget — the selftest uses this for the no-repeat-churn check).
     */
    public int runAll() {
        retryDeferred(); // first: finish what a previous pass couldn't (spec-c)
        int actions = 0;
        if (chatDir != null) actions += rotateChatLogs(chatDir);
        if (screenshotDir != null) actions += rotateScreenshots(screenshotDir);
        if (memoryDir != null) actions += rotateEvolution(memoryDir.resolve("evolution"));
        if (consoleLog != null && capConsoleLog(consoleLog)) actions++;
        return actions;
    }

    public int deferredCount() { return deferred.size(); }

    /**
     * Retry files a previous pass couldn't delete (locked by Defender, say).
     * Budget math NEVER counts a deferred file: its size may already have
     * changed or it may vanish between passes; fresh state is re-read next
     * pass instead of trusting stale numbers.
     */
    private synchronized void retryDeferred() {
        if (deferred.isEmpty()) return;
        List<Path> snapshot = new ArrayList<>(deferred);
        for (Path p : snapshot) {
            try {
                Files.deleteIfExists(p);
                deferred.remove(p); // gone (or vanished) — leave the queue
            } catch (IOException | RuntimeException e) {
                // still locked — stays queued for a future pass
            }
        }
    }

    private synchronized void defer(Path p) {
        if (!deferred.contains(p)) deferred.add(p);
    }

    // ------------------------------------------------------------------
    // chat_logs/ (count budget over chat-*.jsonl dailies; the legacy
    // single-file chat.jsonl archive is never a rotation target)
    // ------------------------------------------------------------------
    /* package-private for tests */
    int rotateChatLogs(Path dir) {
        if (!Files.isDirectory(dir)) return 0;
        List<Path> targets = new ArrayList<>();
        try (DirectoryStream<Path> ds = Files.newDirectoryStream(dir, "chat-*.jsonl")) {
            for (Path p : ds) targets.add(p);
        } catch (IOException e) {
            return 0;
        }
        targets.removeIf(p -> p.getFileName().toString().equals("chat.jsonl"));
        return enforceCountBudget("chat_log", dir, targets, chatLogMaxFiles);
    }

    // ------------------------------------------------------------------
    // screenshots/ (count budget over *.png in the default screenshot dir)
    // ------------------------------------------------------------------
    /* package-private for tests */
    int rotateScreenshots(Path dir) {
        if (!Files.isDirectory(dir)) return 0;
        List<Path> targets = new ArrayList<>();
        try (DirectoryStream<Path> ds = Files.newDirectoryStream(dir, "*.png")) {
            for (Path p : ds) targets.add(p);
        } catch (IOException e) {
            return 0;
        }
        return enforceCountBudget("screenshot", dir, targets, screenshotMaxFiles);
    }

    // ------------------------------------------------------------------
    // evolution/ (byte budget over gen-N.json + gen-N.wav; the rolling
    // champion best.json/best.wav and control.json are never targets)
    // ------------------------------------------------------------------
    /* package-private for tests */
    int rotateEvolution(Path dir) {
        if (!Files.isDirectory(dir)) return 0;
        List<Path> targets = new ArrayList<>();
        try (DirectoryStream<Path> ds = Files.newDirectoryStream(dir)) {
            for (Path p : ds) {
                String n = p.getFileName().toString();
                if (n.startsWith("gen-") && (n.endsWith(".json") || n.endsWith(".wav"))) {
                    targets.add(p);
                }
            }
        } catch (IOException e) {
            return 0;
        }
        return enforceByteBudget("evolution", dir, targets, evolutionMaxBytes);
    }

    // ------------------------------------------------------------------
    // game_console.log (out-of-band truncator, spec-b)
    // ------------------------------------------------------------------
    /**
     * The console log's size RESETS externally whenever ops scripts relaunch
     * the game with {@code > game_console.log} — its size can shrink outside
     * our accounting at any moment. So: never accumulate a running total;
     * re-read the CURRENT size every pass (spec-b: no drift). When over cap,
     * archive a fresh tail (most recent 2 MB) then truncate in place.
     */
    /* package-private for tests */
    boolean capConsoleLog(Path log) {
        long size;
        try {
            if (!Files.isRegularFile(log)) return false;
            size = Files.size(log); // fresh read every pass — no accrued total
            if (size <= consoleLogMaxBytes) return false;
        } catch (IOException e) {
            logEvent("console_log", "cap-fail", String.valueOf(e.getMessage()));
            return false;
        }
        try {
            Path archive = log.resolveSibling("game_console_archived.log");
            // Archive the most recent 2 MB as a forensic tail (best-effort).
            long tail = Math.min(size, 2L * 1024 * 1024);
            byte[] buf = new byte[(int) tail];
            try (var ch = Files.newByteChannel(log, StandardOpenOption.READ)) {
                var bb = java.nio.ByteBuffer.allocate((int) tail);
                ch.position(size - tail);
                while (bb.hasRemaining()) {
                    int r = ch.read(bb);
                    if (r < 0) break;
                }
                bb.flip();
                bb.get(buf);
            }
            Files.write(archive, buf, StandardOpenOption.CREATE,
                StandardOpenOption.TRUNCATE_EXISTING);
            // Fresh size read right before truncate — nothing assumed carried.
            Files.newByteChannel(log, StandardOpenOption.WRITE,
                StandardOpenOption.TRUNCATE_EXISTING).close();
            logEvent("console_log", "cap",
                log.getFileName() + ": " + size + " -> 0 bytes (fresh-size read, tail archived)");
            return true;
        } catch (IOException | RuntimeException e) {
            logEvent("console_log", "cap-fail", String.valueOf(e.getMessage()));
            // Spec-c: never crash the hot path over a log cap.
            return false;
        }
    }

    // ------------------------------------------------------------------
    // Shared machinery
    // ------------------------------------------------------------------

    /** Count-budget rotation: drop oldest until <= cap. Batched per pass. */
    private int enforceCountBudget(String cat, Path dir, List<Path> files, int cap) {
        if (files.size() <= cap) return 0;
        try {
            files.sort(Comparator.comparingLong(this::mtime));
        } catch (RuntimeException e) { return 0; }
        int over = files.size() - cap;
        int batch = Math.min(over, MAX_DELETES_PER_PASS);
        List<String> deleted = new ArrayList<>();
        List<Long> freed = new ArrayList<>();
        for (int i = 0; i < batch; i++) {
            Path p = files.get(i);
            long sz = size(p);
            if (deleteWithRetry(p)) {
                deleted.add(p.getFileName().toString());
                freed.add(sz);
            } else {
                defer(p); // Defender-locked: retry next pass, never crash
            }
        }
        if (!deleted.isEmpty()) {
            logEvent(cat, "rotate", dir.getFileName() + ": deleted " + deleted.size()
                + " old files (over=" + over + ", cap=" + cap + "): " + summarize(deleted));
            for (int i = 0; i < Math.min(3, freed.size()); i++) {
                logEvent(cat, "frees", dir.getFileName() + ": " + deleted.get(i)
                    + " freed " + freed.get(i) + " bytes");
            }
        }
        return deleted.size();
    }

    /**
     * Byte-budget rotation: delete whole files, oldest first, until the shed
     * total covers the over-budget amount. Never partially truncates a file;
     * a single over-cap file is shed whole and the remainder falls next pass.
     */
    private int enforceByteBudget(String cat, Path dir, List<Path> files, long capBytes) {
        long total = 0;
        for (Path p : files) total += size(p);
        if (total <= capBytes) return 0;

        try {
            files.sort(Comparator.comparingLong(this::mtime));
        } catch (RuntimeException e) { return 0; }

        List<String> deleted = new ArrayList<>();
        List<Long> freed = new ArrayList<>();
        long target = total - capBytes;      // bytes we need to shed
        long shed = 0;                        // bytes actually shed so far
        int batch = Math.min(files.size(), MAX_DELETES_PER_PASS);
        for (int i = 0; i < batch && shed < target; i++) {
            Path p = files.get(i);
            long sz = size(p);
            if (deleteWithRetry(p)) {
                deleted.add(p.getFileName().toString());
                freed.add(sz);
                shed += sz;
            } else {
                defer(p);
            }
        }
        if (!deleted.isEmpty()) {
            logEvent(cat, "rotate", dir.getFileName() + ": shed " + shed + "/" + target
                + " bytes over cap " + capBytes + " via " + deleted.size()
                + " deletions: " + summarize(deleted));
            for (int i = 0; i < Math.min(3, freed.size()); i++) {
                logEvent(cat, "frees", dir.getFileName() + ": " + deleted.get(i)
                    + " freed " + freed.get(i) + " bytes");
            }
        }
        return deleted.size();
    }

    /**
     * Spec-c resilient delete: bounded retries with backoff (Defender-scan
     * windows are transient). Returns false if still locked — caller defers.
     */
    private boolean deleteWithRetry(Path p) {
        for (int attempt = 0; attempt <= DELETE_RETRIES; attempt++) {
            try {
                Files.deleteIfExists(p);
                return true; // deleted, or already gone — success either way
            } catch (IOException | RuntimeException e) {
                if (attempt < DELETE_RETRIES) {
                    try { Thread.sleep(DELETE_RETRY_BACKOFF_MS * (attempt + 1)); }
                    catch (InterruptedException ie) {
                        Thread.currentThread().interrupt();
                        return false;
                    }
                }
            }
        }
        return false;
    }

    private long mtime(Path p) {
        try { return Files.getLastModifiedTime(p).toMillis(); }
        catch (IOException e) { return 0L; }
    }

    private long size(Path p) {
        try { return Files.size(p); } catch (IOException e) { return 0; }
    }

    private static String summarize(List<String> names) {
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < Math.min(5, names.size()); i++) {
            if (i > 0) sb.append(",");
            sb.append(names.get(i));
        }
        if (names.size() > 5) sb.append(",+").append(names.size() - 5).append(" more");
        return sb.toString();
    }

    private void logEvent(String category, String event, String detail) {
        String line = "[DiskBudget] " + category + "/" + event + ": " + detail;
        System.out.println(line);                       // visible in game_console.log
        if (telemetry != null) telemetry.record(category, event, detail);
    }
}
