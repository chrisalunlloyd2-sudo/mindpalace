package com.mindpalace.agent.dream;

import com.mindpalace.agent.ModelConfig;
import com.mindpalace.agent.OllamaClient;
import com.mindpalace.world.RepoMapper;

import java.io.File;
import java.io.RandomAccessFile;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Live side of {@link DreamCycle}: collects the night's derived facts from local files, measures the
 * hardening surface, and fires once per night from AgentManager's scheduler. Everything is read-only,
 * except the two report files {@link DreamCycle#publish} writes under reports/dream/.
 */
public final class DreamRunner {

    private static volatile boolean running = false;

    private DreamRunner() {}

    /** Called every few minutes by AgentManager. Cheap unless it is the dream hour and tonight's file is missing. */
    public static void tick(OllamaClient ollama) {
        try {
            boolean on = DreamCycle.enabled(System.getenv("MINDPALACE_DREAM"), System.getProperty("mindpalace.dream"));
            int hour = DreamCycle.dreamHour(System.getProperty("mindpalace.dream.hour"));
            Path root = repoRoot();
            LocalDate today = LocalDate.now();
            boolean ran = Files.exists(DreamCycle.dreamFile(root, today));
            if (running || !DreamCycle.shouldRun(on, LocalDateTime.now().getHour(), hour, ran)) return;
            running = true;
            try {
                Path f = runNight(ollama, root, aigenBase(), today);
                System.out.println("[Dream] night cycle written: " + f);
            } finally {
                running = false;
            }
        } catch (Exception e) {
            System.err.println("[Dream] cycle failed: " + e);
        }
    }

    /** One full night: drop, 8 rounds on the two local seats, publish. */
    public static Path runNight(OllamaClient ollama, Path root, Path aigen, LocalDate date) throws java.io.IOException {
        DreamCycle.Packet p = collect(root, aigen);
        List<String> seats = List.of(ModelConfig.TOOL_MODEL, ModelConfig.CRITIC_MODEL);
        DreamCycle.Seat seat = (model, system, user) -> {
            OllamaClient.assertLocalModel(model);
            return ollama.chat(model, system, user);
        };
        DreamCycle.Night n = DreamCycle.run(date, p, seats, seat, surface -> harden(surface, p, aigen));
        return DreamCycle.publish(root, n);
    }

    // ── the drop ──────────────────────────────────────────────────────────

    private static final Pattern ISSUE = Pattern.compile("#(\\d{1,5})");
    private static final Pattern PREFIX = Pattern.compile("^[0-9a-f]+ ([a-z0-9-]+)(?:\\(|:)");

    public static DreamCycle.Packet collect(Path root, Path aigen) {
        DreamCycle.Packet p = new DreamCycle.Packet();
        long since = System.currentTimeMillis() - 24L * 3600_000L;

        // commits: counts by conventional prefix + referenced issue ids. Never the subject text.
        String log = RepoMapper.SHARED_GIT.run(root.toFile(), "log", "--since=24.hours", "--format=%h %s");
        int total = 0;
        Map<String, Integer> byPrefix = new LinkedHashMap<>();
        Set<String> issues = new LinkedHashSet<>();
        if (log != null && !log.isBlank()) {
            for (String line : log.split("\\R")) {
                if (line.isBlank()) continue;
                total++;
                Matcher m = PREFIX.matcher(line);
                byPrefix.merge(m.find() ? m.group(1) : "other", 1, Integer::sum);
                Matcher im = ISSUE.matcher(line);
                while (im.find() && issues.size() < 8) issues.add("#" + im.group(1));
            }
        }
        p.add("commits", "count24h", String.valueOf(total));
        byPrefix.forEach((k, v) -> p.add("commits", "prefix_" + k, String.valueOf(v)));
        if (!issues.isEmpty()) p.add("commits", "issues", String.join("+", issues));

        // spawns: QUORUM_SPAWN outcomes in task_watch.log, last 24h.
        int ok = 0, failed = 0;
        for (String line : tail(aigen.resolve("todo_management/task_watch.log"), 512 * 1024)) {
            if (!line.contains("QUORUM_SPAWN") || line.length() < 19) continue;
            try {
                long t = LocalDateTime.parse(line.substring(0, 19))
                    .atZone(java.time.ZoneId.systemDefault()).toInstant().toEpochMilli();
                if (t < since) continue;
            } catch (RuntimeException e) { continue; }
            if (line.contains("SPAWN_FAILED")) failed++; else if (line.contains("kanban:t_")) ok++;
        }
        p.add("spawns", "ok24h", String.valueOf(ok));
        p.add("spawns", "failed24h", String.valueOf(failed));

        // quorum: verdict counts + most frequent proposal type (a label), last 24h.
        int appr = 0, rej = 0, other = 0;
        Map<String, Integer> types = new LinkedHashMap<>();
        Pattern ts = Pattern.compile("\"timestamp\":(\\d+)");
        Pattern out = Pattern.compile("\"outcome\":\"([A-Z_]+)\"");
        Pattern type = Pattern.compile("\"proposal_type\":\"([a-z_]+)\"");
        for (String line : tail(aigen.resolve("quorum_ledger.jsonl"), 1024 * 1024)) {
            Matcher tm = ts.matcher(line);
            if (!tm.find() || Long.parseLong(tm.group(1)) < since) continue;
            Matcher om = out.matcher(line);
            String o = om.find() ? om.group(1) : "";
            if (o.equals("APPROVED")) appr++; else if (o.equals("REJECTED")) rej++; else other++;
            Matcher ty = type.matcher(line);
            if (ty.find()) types.merge(ty.group(1), 1, Integer::sum);
        }
        p.add("quorum", "approved24h", String.valueOf(appr));
        p.add("quorum", "rejected24h", String.valueOf(rej));
        p.add("quorum", "other24h", String.valueOf(other));
        types.entrySet().stream().max(Map.Entry.comparingByValue())
            .ifPresent(e -> p.add("quorum", "top_type", e.getKey()));

        // health: free space on the game disk and on the backup destination.
        p.add("health", "c_free_gb", gb(root.toFile().getUsableSpace()));
        File dest = backupDest();
        p.add("health", "backup_dest_exists", String.valueOf(dest.isDirectory()));
        p.add("health", "backup_free_gb", dest.isDirectory() ? gb(dest.getUsableSpace()) : "0");
        return p;
    }

    // ── round 8 ───────────────────────────────────────────────────────────

    public static DreamCycle.Verdict harden(String surface, DreamCycle.Packet p, Path aigen) {
        switch (surface) {
            case "disk-pressure": {
                double free = new File(repoRoot().toFile().getAbsolutePath()).getUsableSpace() / 1e9;
                return new DreamCycle.Verdict(surface, "game disk free >= 10 GB",
                    String.format(Locale.ROOT, "free=%.1fGB", free), free >= 10.0);
            }
            case "backup-destination": {
                File d = backupDest();
                double free = d.isDirectory() ? d.getUsableSpace() / 1e9 : 0;
                return new DreamCycle.Verdict(surface, "backup destination exists and has >= 1 GB free",
                    String.format(Locale.ROOT, "dest=%s exists=%s free=%.2fGB", d.getPath().replace(' ', '_'),
                        d.isDirectory(), free), d.isDirectory() && free >= 1.0);
            }
            case "spawn-health": {
                String[] lines = p.render("spawns").split("\\R");
                int failed = 0;
                for (String l : lines) if (l.startsWith("spawns.failed24h=")) failed = Integer.parseInt(l.substring(17));
                return new DreamCycle.Verdict(surface, "zero SPAWN_FAILED in task_watch.log over 24h",
                    p.render("spawns").trim().replace('\n', ' '), failed == 0);
            }
            default: { // ledger-freshness
                File l = aigen.resolve("quorum_ledger.jsonl").toFile();
                long ageMin = l.isFile() ? (System.currentTimeMillis() - l.lastModified()) / 60000L : -1;
                return new DreamCycle.Verdict("ledger-freshness", "quorum_ledger.jsonl written within 6 h",
                    "age_min=" + ageMin, ageMin >= 0 && ageMin <= 360);
            }
        }
    }

    // ── helpers ───────────────────────────────────────────────────────────

    static Path repoRoot() {
        String r = System.getProperty("mindpalace.dream.root");
        return (r != null && !r.isBlank()) ? Paths.get(r) : Paths.get("").toAbsolutePath();
    }

    static Path aigenBase() {
        String a = System.getProperty("aigen.home", System.getenv("AIGEN_HOME"));
        return Paths.get(a != null && !a.isBlank() ? a : System.getProperty("user.home") + "/AIGEN_SYS");
    }

    /** Same resolution order as BackupManager: property, env, D:/mindpalace_backup. */
    static File backupDest() {
        String d = System.getProperty("mindpalace.backup.dir", System.getenv("MINDPALACE_BACKUP_DIR"));
        return new File(d != null && !d.isBlank() ? d : "D:/mindpalace_backup");
    }

    private static String gb(long bytes) {
        return String.format(Locale.ROOT, "%.1f", bytes / 1e9);
    }

    /** The last {@code maxBytes} of a file as lines (first partial line dropped). Empty if unreadable. */
    static List<String> tail(Path f, int maxBytes) {
        try (RandomAccessFile raf = new RandomAccessFile(f.toFile(), "r")) {
            long len = raf.length();
            long start = Math.max(0, len - maxBytes);
            byte[] buf = new byte[(int) (len - start)];
            raf.seek(start);
            raf.readFully(buf);
            String s = new String(buf, StandardCharsets.UTF_8);
            List<String> lines = new java.util.ArrayList<>(List.of(s.split("\\R")));
            if (start > 0 && !lines.isEmpty()) lines.remove(0);
            return lines;
        } catch (Exception e) {
            return List.of();
        }
    }
}
