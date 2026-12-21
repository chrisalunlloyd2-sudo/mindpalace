package com.mindpalace.agent.dream;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Nightly dream cycle, run entirely by MindPalace's own local small models
 * (Chris, 2026-12-20: "all local ... the small language models", not Hermes, not a cloud model).
 * The shape follows muse-home DREAM-PROTOCOL.md, scaled to one cell.
 *
 * <ol>
 *   <li><b>Drop:</b> a {@link Packet} of DERIVED facts only: counts, ids, labels, dates, tags and scores.
 *       {@link #isDerived} rejects anything with whitespace or prose, so no commit message, mail body,
 *       name or quote can reach a prompt or the report. This is the handling rule Chris accepted.</li>
 *   <li><b>Rounds 1-7:</b> each round pairs two sources (round 7 reads all of them). One local model
 *       (the idea seat) proposes ONE action, and the other model scores it. Seats rotate nightly.
 *       A score of {@link #PROMOTE_AT} or higher stages the action. Lower is an ember, and an abstaining
 *       seat is also an ember, never dropped.</li>
 *   <li><b>Round 8 (HARDEN):</b> no model. One hardening surface (rotating nightly) is MEASURED, and the
 *       verdict line carries the numbers: evidence, not assertions.</li>
 *   <li><b>Publish:</b> {@code reports/dream/DREAM-<date>.md} plus a gem candidate in
 *       {@code reports/dream/gems/}. Staging is file-only. Nothing is written to kanban or GitHub,
 *       because autonomous writes never land on their own (AGENTS.md rule 9).</li>
 * </ol>
 *
 * Off-switch: {@code MINDPALACE_DREAM=0} (env) or {@code -Dmindpalace.dream=0}. Hour:
 * {@code -Dmindpalace.dream.hour} (default 2, local time). Runs at most once per date: the dream file is the guard.
 */
public final class DreamCycle {

    public static final int ROUNDS = 8;
    public static final double PROMOTE_AT = 0.7;
    public static final int DEFAULT_HOUR = 2;

    private DreamCycle() {}

    // ── switches ──────────────────────────────────────────────────────────

    /** On unless env or property says 0/false/off/no. The property wins (it rides relaunchSelf's JVM args). */
    public static boolean enabled(String envValue, String propValue) {
        String v = (propValue != null && !propValue.isBlank()) ? propValue : envValue;
        if (v == null) return true;
        String s = v.trim().toLowerCase(Locale.ROOT);
        return !(s.equals("0") || s.equals("false") || s.equals("off") || s.equals("no"));
    }

    /** Dream hour 0-23 from a property value, default {@link #DEFAULT_HOUR} when unset or garbage. */
    public static int dreamHour(String propValue) {
        try {
            int h = Integer.parseInt(propValue == null ? "" : propValue.trim());
            return (h >= 0 && h <= 23) ? h : DEFAULT_HOUR;
        } catch (NumberFormatException e) {
            return DEFAULT_HOUR;
        }
    }

    /** True when the trigger should fire: enabled, at the dream hour, and tonight's file not yet written. */
    public static boolean shouldRun(boolean enabled, int hourNow, int dreamHour, boolean alreadyRanToday) {
        return enabled && hourNow == dreamHour && !alreadyRanToday;
    }

    public static Path dreamFile(Path repoRoot, LocalDate date) {
        return repoRoot.resolve("reports/dream/DREAM-" + date + ".md");
    }

    // ── derived-facts-only packet ─────────────────────────────────────────

    private static final Pattern DERIVED = Pattern.compile("[A-Za-z0-9_.:#/+%=-]{1,64}");

    /** A derived fact is a single token: a number, id, label, date, tag or score. Any whitespace = prose = refused. */
    public static boolean isDerived(String value) {
        return value != null && DERIVED.matcher(value).matches();
    }

    /** The night's drop: source -> (key -> value), derived values only. */
    public static final class Packet {
        private final Map<String, Map<String, String>> bySource = new LinkedHashMap<>();
        private int refused = 0;

        /** Adds a fact. Returns false (and counts a refusal) if the value is not a derived token. */
        public boolean add(String source, String key, String value) {
            if (!isDerived(source) || !isDerived(key) || !isDerived(value)) { refused++; return false; }
            bySource.computeIfAbsent(source, s -> new LinkedHashMap<>()).put(key, value);
            return true;
        }

        public List<String> sources() { return new ArrayList<>(bySource.keySet()); }
        public int refused() { return refused; }
        public int size() { return bySource.values().stream().mapToInt(Map::size).sum(); }

        /** "source.key=value" lines for the given sources (all sources when none are given). */
        public String render(String... sources) {
            List<String> pick = sources.length == 0 ? sources() : List.of(sources);
            StringBuilder sb = new StringBuilder();
            for (String s : pick) {
                Map<String, String> m = bySource.get(s);
                if (m == null) continue;
                for (Map.Entry<String, String> e : m.entrySet())
                    sb.append(s).append('.').append(e.getKey()).append('=').append(e.getValue()).append('\n');
            }
            return sb.toString();
        }
    }

    // ── seats and hardening (injected so the selftest is hermetic) ────────

    /** One local-model call. Return null on any failure; the round then abstains. */
    public interface Seat { String ask(String model, String system, String user); }

    /** Round 8: measure one surface. */
    public interface Hardener { Verdict check(String surface); }

    public record Verdict(String surface, String check, String evidence, boolean pass) {}

    public static final List<String> SURFACES =
        List.of("disk-pressure", "backup-destination", "spawn-health", "ledger-freshness");

    public static String surfaceFor(LocalDate date) {
        return SURFACES.get(Math.floorMod(date.getDayOfYear(), SURFACES.size()));
    }

    // ── one round ─────────────────────────────────────────────────────────

    public record Round(int n, String pairing, String ideaSeat, String scoreSeat,
                        String idea, Double score, String status) {
        public boolean promoted() { return "STAGED".equals(status); }
    }

    static final String IDEA_SYSTEM =
        "You are a dream-cycle seat for the MindPalace game. The facts are counts, ids and labels only. "
      + "Reply with exactly one line: IDEA: <one concrete action for tomorrow, at most 20 words>";
    static final String SCORE_SYSTEM =
        "You score dream-cycle ideas. Given facts and an idea, rate 0.0 to 1.0 how well the facts support "
      + "the idea and how actionable it is. Reply with exactly one line: SCORE: <number>";

    private static final Pattern IDEA_P = Pattern.compile("IDEA:\\s*(.+)", Pattern.CASE_INSENSITIVE);
    private static final Pattern SCORE_P = Pattern.compile("SCORE:\\s*([01](?:\\.\\d+)?)", Pattern.CASE_INSENSITIVE);

    /** The idea text after "IDEA:", one line, capped at 160 chars. Null if absent. */
    public static String parseIdea(String reply) {
        if (reply == null) return null;
        Matcher m = IDEA_P.matcher(reply);
        if (!m.find()) return null;
        String s = m.group(1).split("\\R", 2)[0].trim();
        if (s.isEmpty()) return null;
        return s.length() > 160 ? s.substring(0, 160) : s;
    }

    /** The score after "SCORE:" in [0,1]. Null if absent or out of range. */
    public static Double parseScore(String reply) {
        if (reply == null) return null;
        Matcher m = SCORE_P.matcher(reply);
        if (!m.find()) return null;
        double d = Double.parseDouble(m.group(1));
        return (d >= 0.0 && d <= 1.0) ? d : null;
    }

    /** The seven pairings for rounds 1-7: every pair of the first four sources, then all of them. */
    public static List<String[]> pairings(List<String> sources) {
        List<String[]> out = new ArrayList<>();
        List<String> s = sources.size() > 4 ? sources.subList(0, 4) : sources;
        for (int i = 0; i < s.size() && out.size() < 6; i++)
            for (int j = i + 1; j < s.size() && out.size() < 6; j++)
                out.add(new String[]{s.get(i), s.get(j)});
        while (out.size() < 6 && !s.isEmpty()) out.add(new String[]{s.get(out.size() % s.size())});
        out.add(sources.toArray(new String[0]));
        return out;
    }

    // ── the cycle ─────────────────────────────────────────────────────────

    public record Night(LocalDate date, Packet packet, List<Round> rounds, Verdict harden) {
        public List<Round> staged() { return rounds.stream().filter(Round::promoted).toList(); }
    }

    /** Runs all eight rounds. {@code models} must hold two local models; seats rotate by day of year. */
    public static Night run(LocalDate date, Packet packet, List<String> models, Seat seat, Hardener hardener) {
        List<Round> rounds = new ArrayList<>();
        List<String[]> pairs = pairings(packet.sources());
        int rot = date.getDayOfYear();
        for (int i = 0; i < ROUNDS - 1; i++) {
            String[] pair = pairs.get(i);
            String pairing = String.join(" x ", pair);
            String ideaSeat = models.get(Math.floorMod(rot + i, models.size()));
            String scoreSeat = models.get(Math.floorMod(rot + i + 1, models.size()));
            String facts = packet.render(pair);
            String idea = null;
            Double score = null;
            try { idea = parseIdea(seat.ask(ideaSeat, IDEA_SYSTEM, facts)); } catch (RuntimeException ignored) { }
            if (idea != null) {
                try {
                    score = parseScore(seat.ask(scoreSeat, SCORE_SYSTEM, facts + "\nIDEA: " + idea));
                } catch (RuntimeException ignored) { }
            }
            String status = (idea == null || score == null) ? "EMBER (seat abstained)"
                : score >= PROMOTE_AT ? "STAGED" : "EMBER";
            rounds.add(new Round(i + 1, pairing, ideaSeat, scoreSeat, idea, score, status));
        }
        String surface = surfaceFor(date);
        Verdict v;
        try { v = hardener.check(surface); } catch (RuntimeException e) { v = null; }
        if (v == null) v = new Verdict(surface, "probe", "probe failed: no measurement", false);
        rounds.add(new Round(ROUNDS, "HARDEN " + surface, "-", "-",
            v.check() + " | " + v.evidence(), null, v.pass() ? "PASS" : "FAIL"));
        return new Night(date, packet, rounds, v);
    }

    // ── publish ───────────────────────────────────────────────────────────

    public static String renderDream(Night n) {
        StringBuilder sb = new StringBuilder();
        sb.append("# DREAM ").append(n.date()).append(" — MindPalace (local seats)\n\n");
        sb.append("Run by MindPalace's local small models. Facts are derived only (counts, ids, labels, dates, tags, scores); ")
          .append(n.packet().refused()).append(" non-derived value(s) refused at the drop.\n\n");
        sb.append("## Drop\n\n```\n").append(n.packet().render()).append("```\n\n");
        sb.append("## Rounds\n\n| # | pairing | idea seat | score seat | idea | score | status |\n|---|---|---|---|---|---|---|\n");
        for (Round r : n.rounds()) {
            sb.append("| ").append(r.n()).append(" | ").append(r.pairing()).append(" | ").append(r.ideaSeat())
              .append(" | ").append(r.scoreSeat()).append(" | ")
              .append(r.idea() == null ? "—" : r.idea().replace("|", "/"))
              .append(" | ").append(r.score() == null ? "—" : String.format(Locale.ROOT, "%.2f", r.score()))
              .append(" | ").append(r.status()).append(" |\n");
        }
        List<Round> staged = n.staged();
        sb.append("\n## Staged for tomorrow (").append(staged.size()).append(")\n\n");
        if (staged.isEmpty()) sb.append("Nothing reached ").append(PROMOTE_AT).append(". Embers carry to the next night.\n");
        for (Round r : staged) sb.append("- [ ] ").append(r.idea()).append(" (round ").append(r.n())
            .append(", score ").append(String.format(Locale.ROOT, "%.2f", r.score())).append(")\n");
        Verdict v = n.harden();
        sb.append("\n## Hardening verdict\n\n").append("surface=").append(v.surface()).append(" | check=").append(v.check())
          .append(" | evidence=").append(v.evidence()).append(" | ").append(v.pass() ? "PASS" : "FAIL").append('\n');
        sb.append("\nStaging is file-only: no kanban card or GitHub write is made by this cycle.\n");
        return sb.toString();
    }

    /** Gem candidate from the night's decisions (muse-home gem shape). Null if nothing was staged. */
    public static String renderGem(Night n) {
        List<Round> staged = n.staged();
        if (staged.isEmpty()) return null;
        double avg = staged.stream().mapToDouble(Round::score).average().orElse(0);
        StringBuilder sb = new StringBuilder();
        sb.append("# Gem gem-").append(n.date()).append("-mindpalace (candidate)\n\n**Pattern:** ")
          .append(staged.size()).append(" action(s) the local seats staged for ").append(n.date().plusDays(1)).append(":\n");
        for (Round r : staged) sb.append("- ").append(r.idea()).append('\n');
        sb.append("\n**Provenance:** reports/dream/DREAM-").append(n.date())
          .append(".md, MindPalace local dream cycle (models: ").append(staged.get(0).ideaSeat()).append(" and peers).\n\n")
          .append("**Meaning score:** ").append(String.format(Locale.ROOT, "%.2f", avg))
          .append(" (mean seat score of staged actions). **Candidate, not promoted.**\n\n")
          .append("**SIG-1:** pending — computed hive-side at promotion, not fabricated here.\n");
        return sb.toString();
    }

    /** Writes the dream file (and gem, if any). Returns the dream file path. */
    public static Path publish(Path repoRoot, Night n) throws java.io.IOException {
        Path f = dreamFile(repoRoot, n.date());
        Files.createDirectories(f.getParent());
        Files.writeString(f, renderDream(n), StandardCharsets.UTF_8);
        String gem = renderGem(n);
        if (gem != null) {
            Path g = repoRoot.resolve("reports/dream/gems/gem-" + n.date() + "-mindpalace.md");
            Files.createDirectories(g.getParent());
            Files.writeString(g, gem, StandardCharsets.UTF_8);
        }
        return f;
    }
}
