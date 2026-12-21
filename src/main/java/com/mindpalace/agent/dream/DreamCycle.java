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
 *       seat is also an ember, never dropped. Off-format replies are KEPT (Chris, 2026-12-21): they are
 *       still scored, and each such round's verbatim text goes to {@code reports/dream/freeform/}.</li>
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

    /** One round. {@code rawIdea}/{@code rawScore} are the seats' verbatim replies (null = no reply). */
    public record Round(int n, String pairing, String ideaSeat, String scoreSeat,
                        String idea, Double score, String status, String rawIdea, String rawScore) {
        public Round(int n, String pairing, String ideaSeat, String scoreSeat, String idea, Double score, String status) {
            this(n, pairing, ideaSeat, scoreSeat, idea, score, status, null, null);
        }
        public boolean promoted() { return "STAGED".equals(status); }
        /** Chris 2026-12-21: off-format output is kept, never discarded. True when either reply ignored
         *  the IDEA:/SCORE: format or failed to parse, so the round gets its own freeform artifact. */
        public boolean freeform() {
            boolean ideaOff = rawIdea != null && !rawIdea.isBlank() && (idea == null || !IDEA_P.matcher(rawIdea).find());
            boolean scoreOff = rawScore != null && !rawScore.isBlank() && (score == null || !SCORE_P.matcher(rawScore).find());
            return ideaOff || scoreOff;
        }
    }

    /** Verbatim replies are capped at this many chars per seat in the freeform artifact. */
    public static final int FREEFORM_CAP = 8000;

    // 2026-12-21: the first real night abstained 7/7 — the 1B seats echoed a fact instead of
    // "IDEA: ...". A worked example + the format repeated at the end of the user turn fixed it in
    // a live probe (8/8 usable replies across both seats), and the parsers now accept the common
    // near-misses (no prefix, bare score, N/10) while still refusing an echoed key=value fact.
    static final String IDEA_SYSTEM =
        "You are a dream-cycle seat for the MindPalace game. You read facts (counts, ids, labels) and propose "
      + "ONE concrete action for tomorrow. Do not repeat the facts.\n"
      + "Example facts:\nspawns.failed24h=3\nquorum.top_type=system_health_check\n"
      + "Example answer:\nIDEA: Investigate the 3 failed spawns before approving more health checks.\n"
      + "Answer with exactly one line that starts with IDEA:";
    static final String SCORE_SYSTEM =
        "You score dream-cycle ideas for the MindPalace game. Given facts and an idea, rate from 0.0 to 1.0 how well "
      + "the facts support the idea and how actionable it is.\n"
      + "Example answer:\nSCORE: 0.6\n"
      + "Answer with exactly one line that starts with SCORE: followed by one number.";
    static final String IDEA_ASK = "\n\nYour answer (one line, starts with IDEA:):";
    static final String SCORE_ASK = "\n\nYour answer (one line, starts with SCORE:):";

    private static final Pattern IDEA_P = Pattern.compile("IDEA:\\s*(.+)", Pattern.CASE_INSENSITIVE);
    private static final Pattern SCORE_P = Pattern.compile("SCORE:\\s*([01]?(?:\\.\\d+)?)", Pattern.CASE_INSENSITIVE);
    private static final Pattern FACT_LINE = Pattern.compile("^[\\w.:#/+%-]+\\s*[=:]\\s*\\S+$");
    private static final Pattern OUT_OF_TEN = Pattern.compile("\\b(10|\\d)(?:\\.\\d+)?\\s*/\\s*10\\b");
    private static final Pattern UNIT = Pattern.compile("(?<![\\d.])(0?\\.\\d+|[01](?:\\.0+)?)(?![\\d.])");

    /** The idea: text after "IDEA:" or, failing that, the first prose line of 3+ words that is not an
     *  echoed fact (key=value) or a section label. One line, capped at 160 chars. Null if none. */
    public static String parseIdea(String reply) {
        if (reply == null) return null;
        Matcher m = IDEA_P.matcher(reply);
        String s = null;
        if (m.find()) {
            s = m.group(1).split("\\R", 2)[0].trim();
        } else {
            for (String line : reply.split("\\R")) {
                String t = line.trim().replaceFirst("^[-*>\"'\\s\\d.)]+", "").replaceAll("[\"']+$", "").trim();
                if (t.isEmpty() || FACT_LINE.matcher(t).matches() || t.endsWith(":")) continue;
                if (t.split("\\s+").length < 3) continue;
                s = t;
                break;
            }
        }
        if (s == null || s.isEmpty()) return null;
        return s.length() > 160 ? s.substring(0, 160) : s;
    }

    /** A score in [0,1]: after "SCORE:", else "N/10" scaled, else a reply that is only a number in [0,1].
     *  Null if absent or out of range. */
    public static Double parseScore(String reply) {
        if (reply == null) return null;
        Matcher m = SCORE_P.matcher(reply);
        if (m.find() && !m.group(1).isEmpty() && !m.group(1).equals(".")) {
            int end = m.end(1);
            if (end < reply.length() && (Character.isDigit(reply.charAt(end)) || reply.charAt(end) == '.')) return null;
            double d = Double.parseDouble(m.group(1));
            return (d >= 0.0 && d <= 1.0) ? d : null;
        }
        if (IDEA_P.matcher(reply).find()) return null;   // an idea echoed back is not a score
        Matcher t = OUT_OF_TEN.matcher(reply);
        if (t.find()) {
            double d = Double.parseDouble(t.group(0).split("/")[0].trim()) / 10.0;
            return (d >= 0.0 && d <= 1.0) ? d : null;
        }
        // Bare number only when the whole reply IS the number ("0.7"): prose like "1 fix" never scores.
        String bare = reply.trim().replaceAll("[.\\s]+$", "");
        Matcher u = UNIT.matcher(bare);
        return (u.matches()) ? Double.parseDouble(u.group(1)) : null;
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
            String idea = null, rawIdea = null, rawScore = null;
            Double score = null;
            try { rawIdea = seat.ask(ideaSeat, IDEA_SYSTEM, facts + IDEA_ASK); } catch (RuntimeException ignored) { }
            idea = parseIdea(rawIdea);
            // Chris 2026-12-21: a seat that wanders off-format still gets scored on what it said.
            String toScore = idea != null ? idea
                : (rawIdea == null || rawIdea.isBlank()) ? null : oneLine(rawIdea, 400);
            if (toScore != null) {
                try { rawScore = seat.ask(scoreSeat, SCORE_SYSTEM, facts + "\nIDEA: " + toScore + SCORE_ASK); }
                catch (RuntimeException ignored) { }
                score = parseScore(rawScore);
            }
            String status;
            if (toScore == null) status = "EMBER (seat abstained)";                 // no reply at all
            else if (idea == null) status = "FREEFORM (kept)";                       // off-format: kept, never staged
            else if (score == null) status = "EMBER (unscored, kept)";
            else status = score >= PROMOTE_AT ? "STAGED" : "EMBER";
            rounds.add(new Round(i + 1, pairing, ideaSeat, scoreSeat, idea, score, status, rawIdea, rawScore));
        }
        String surface = surfaceFor(date);
        Verdict v;
        try { v = hardener.check(surface); } catch (RuntimeException e) { v = null; }
        if (v == null) v = new Verdict(surface, "probe", "probe failed: no measurement", false);
        rounds.add(new Round(ROUNDS, "HARDEN " + surface, "-", "-",
            v.check() + " | " + v.evidence(), null, v.pass() ? "PASS" : "FAIL"));
        return new Night(date, packet, rounds, v);
    }

    static String oneLine(String s, int cap) {
        String t = s.replaceAll("\\s+", " ").trim();
        return t.length() > cap ? t.substring(0, cap) : t;
    }

    // ── publish ───────────────────────────────────────────────────────────

    public static Path freeformFile(Path repoRoot, LocalDate date, int round) {
        return repoRoot.resolve("reports/dream/freeform/DREAM-" + date + "-r" + round + ".md");
    }

    private static String verbatim(String raw) {
        if (raw == null) return "(no reply)\n";
        String body = raw.length() > FREEFORM_CAP
            ? raw.substring(0, FREEFORM_CAP) + "\n[... " + (raw.length() - FREEFORM_CAP) + " more chars not kept]" : raw;
        return "~~~~text\n" + body.replace("~~~~", "~ ~ ~ ~") + "\n~~~~\n";
    }

    /** The freeform artifact for one off-format round: everything the seats said, verbatim. */
    public static String renderFreeform(Night n, Round r) {
        StringBuilder sb = new StringBuilder();
        sb.append("# DREAM ").append(n.date()).append(" round ").append(r.n()).append(" — freeform (kept)\n\n")
          .append("The seat answered off-format. Per Chris (2026-12-21) nothing is thrown away for ignoring the format: ")
          .append("this is what it built, verbatim. Not staged; read it for what it is.\n\n")
          .append("- pairing: ").append(r.pairing()).append('\n')
          .append("- idea seat: ").append(r.ideaSeat()).append(" | score seat: ").append(r.scoreSeat()).append('\n')
          .append("- parsed idea: ").append(r.idea() == null ? "—" : r.idea()).append('\n')
          .append("- score: ").append(r.score() == null ? "—" : String.format(Locale.ROOT, "%.2f", r.score()))
          .append(" | status: ").append(r.status()).append("\n\n")
          .append("## Idea seat said\n\n").append(verbatim(r.rawIdea()))
          .append("\n## Score seat said\n\n").append(verbatim(r.rawScore()));
        return sb.toString();
    }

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
              .append(r.idea() != null ? r.idea().replace("|", "/")
                    : r.rawIdea() != null && !r.rawIdea().isBlank()
                        ? "freeform: " + oneLine(r.rawIdea(), 80).replace("|", "/") : "—")
              .append(" | ").append(r.score() == null ? "—" : String.format(Locale.ROOT, "%.2f", r.score()))
              .append(" | ").append(r.status()).append(" |\n");
        }
        List<Round> staged = n.staged();
        sb.append("\n## Staged for tomorrow (").append(staged.size()).append(")\n\n");
        if (staged.isEmpty()) sb.append("Nothing reached ").append(PROMOTE_AT).append(". Embers carry to the next night.\n");
        for (Round r : staged) sb.append("- [ ] ").append(r.idea()).append(" (round ").append(r.n())
            .append(", score ").append(String.format(Locale.ROOT, "%.2f", r.score())).append(")\n");
        List<Round> free = n.rounds().stream().filter(Round::freeform).toList();
        if (!free.isEmpty()) {
            sb.append("\n## Freeform (kept, ").append(free.size()).append(")\n\n")
              .append("Off-format output is kept, not discarded. Each round's full text:\n");
            for (Round r : free) sb.append("- round ").append(r.n()).append(": `freeform/DREAM-").append(n.date())
                .append("-r").append(r.n()).append(".md` (").append(r.status()).append(")\n");
        }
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

    /** Writes the dream file, one freeform file per off-format round, and the gem (if any). Returns the dream file path. */
    public static Path publish(Path repoRoot, Night n) throws java.io.IOException {
        Path f = dreamFile(repoRoot, n.date());
        Files.createDirectories(f.getParent());
        Files.writeString(f, renderDream(n), StandardCharsets.UTF_8);
        for (Round r : n.rounds()) {
            if (!r.freeform()) continue;
            Path ff = freeformFile(repoRoot, n.date(), r.n());
            Files.createDirectories(ff.getParent());
            Files.writeString(ff, renderFreeform(n, r), StandardCharsets.UTF_8);
        }
        String gem = renderGem(n);
        if (gem != null) {
            Path g = repoRoot.resolve("reports/dream/gems/gem-" + n.date() + "-mindpalace.md");
            Files.createDirectories(g.getParent());
            Files.writeString(g, gem, StandardCharsets.UTF_8);
        }
        return f;
    }
}
