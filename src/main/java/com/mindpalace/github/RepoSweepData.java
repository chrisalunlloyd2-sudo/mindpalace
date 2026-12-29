package com.mindpalace.github;

import com.mindpalace.agent.KnowledgeGraph;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;

/**
 * H36a (#128): nightly repo-sweep ingest — reads scripts/repo_sweep.py's
 * latest.json (mindpalace_memory/repo_sweep/) and surfaces two per-repo
 * KnowledgeGraph attributes next to the #125 health rollup:
 *
 *   swept_issues   — open issue count at last sweep
 *   swept_push_days — days since last push (-1 = never pushed)
 *
 * The Python sweep itself is quota-free (one /user/repos walk, ~2 requests
 * for the whole fleet; zero LLM calls). This class is pure stdlib JSON
 * parsing + ingest — no network. Additive only: RepoScanner.mergeRemoteRepos
 * is untouched, and attributes live OUTSIDE the KG build() swap so they
 * survive LiveUpdate rebuilds (same pattern as the health attributes).
 */
public final class RepoSweepData {

    private RepoSweepData() { }

    /** One repo's swept facts (subset of the Python record). */
    public static final class SweptRepo {
        public final String repo;
        public final int openIssues;
        public final int pushDays; // -1 = never pushed

        SweptRepo(String repo, int openIssues, int pushDays) {
            this.repo = repo;
            this.openIssues = openIssues;
            this.pushDays = pushDays;
        }
    }

    /** Parse latest.json body into {@link SweptRepo} records. Null-safe. */
    public static List<SweptRepo> parse(String json) {
        if (json == null || json.isBlank()) return java.util.List.of();
        try {
            com.google.gson.JsonArray items = com.google.gson.JsonParser
                .parseString(json).getAsJsonObject()
                .getAsJsonArray("items");
            java.util.List<SweptRepo> out = new java.util.ArrayList<>();
            for (com.google.gson.JsonElement el : items) {
                com.google.gson.JsonObject o = el.getAsJsonObject();
                if (!o.has("repo") || o.get("repo").isJsonNull()) continue;
                int issues = o.has("open_issues") && !o.get("open_issues").isJsonNull()
                    ? o.get("open_issues").getAsInt() : 0;
                int days = o.has("push_days") && !o.get("push_days").isJsonNull()
                    ? o.get("push_days").getAsInt() : -1;
                out.add(new SweptRepo(o.get("repo").getAsString(), issues, days));
            }
            return out;
        } catch (Exception e) {
            System.err.println("[RepoSweepData] parse failed: " + e.getMessage());
            return java.util.List.of();
        }
    }

    /**
     * Ingest sweep records into the KG. Overwrites sweep attributes only —
     * health and all other attributes untouched. Returns repos ingested.
     */
    public static int ingest(KnowledgeGraph kg, List<SweptRepo> recs) {
        if (kg == null || recs == null) return 0;
        for (SweptRepo r : recs) {
            kg.setAttribute(r.repo, "swept_issues", String.valueOf(r.openIssues));
            kg.setAttribute(r.repo, "swept_push_days", String.valueOf(r.pushDays));
        }
        return recs.size();
    }

    /** A list dated more than this many days ago is not trusted (rule 5). Today and yesterday pass. */
    public static final int MAX_LIST_AGE_DAYS = 1;

    /**
     * #472 step C: the private repo names the public-channel guard may rely on, or <b>null</b> when the list must not be trusted
     * (the guard then refuses every automatic public write). The list is trusted only if ALL of these hold:
     * <ol>
     *   <li>the text parses (a missing or cut-off file does not);</li>
     *   <li>its {@code repos} number equals the number of entries;</li>
     *   <li>every entry has a repo name and a true-or-false {@code private} flag;</li>
     *   <li>at least one repo is private (a limited token sees none);</li>
     *   <li>it is dated today or yesterday, never the future.</li>
     * </ol>
     * Names come back lower-cased. Pure: the clock is an argument. Reference table: 472_names_source_check.py (10 rows).
     */
    public static java.util.Set<String> privateNames(String json, java.time.LocalDate today) {
        if (json == null || today == null) return null;
        try {
            com.google.gson.JsonObject d = com.google.gson.JsonParser.parseString(json).getAsJsonObject();
            com.google.gson.JsonArray items = d.getAsJsonArray("items");
            java.time.LocalDate made = java.time.LocalDate.parse(d.get("generated").getAsString());
            if (items == null || !d.has("repos") || d.get("repos").getAsInt() != items.size()) return null;
            java.util.Set<String> names = new java.util.HashSet<>();
            for (com.google.gson.JsonElement el : items) {
                if (!el.isJsonObject()) return null;
                com.google.gson.JsonObject o = el.getAsJsonObject();
                if (!o.has("repo") || !o.get("repo").isJsonPrimitive() || o.get("repo").getAsString().isEmpty()) return null;
                com.google.gson.JsonElement flag = o.get("private");
                if (flag == null || !flag.isJsonPrimitive() || !flag.getAsJsonPrimitive().isBoolean()) return null;
                if (flag.getAsBoolean()) names.add(o.get("repo").getAsString().toLowerCase(java.util.Locale.ROOT));
            }
            long age = java.time.temporal.ChronoUnit.DAYS.between(made, today);
            if (age < 0 || age > MAX_LIST_AGE_DAYS) return null;
            return names.isEmpty() ? null : names;
        } catch (RuntimeException e) {
            return null;   // not JSON, wrong shape, bad date, non-numeric count: all mean "do not trust"
        }
    }

    /** As {@link #privateNames(String, java.time.LocalDate)}, reading latest.json from the sweep data dir. A missing file is null. */
    public static java.util.Set<String> privateNames(Path dir, java.time.LocalDate today) {
        if (dir == null) return null;
        Path latest = dir.resolve("latest.json");
        try {
            return Files.isRegularFile(latest) ? privateNames(Files.readString(latest), today) : null;
        } catch (IOException e) {
            return null;
        }
    }

    /** Load + ingest latest.json from the sweep data dir. Returns repos, 0 when absent/failed. */
    public static int ingest(KnowledgeGraph kg, Path sweepDir) {
        if (kg == null || sweepDir == null) return 0;
        Path latest = sweepDir.resolve("latest.json");
        if (!Files.isRegularFile(latest)) return 0;
        try {
            return ingest(kg, parse(Files.readString(latest)));
        } catch (IOException e) {
            System.err.println("[RepoSweepData] read failed: " + e.getMessage());
            return 0;
        }
    }
}