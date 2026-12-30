package com.mindpalace.labs;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * LAB-0 (docs/LABS_AND_VIPEROS.md §2) — the LabRunner skeleton.
 *
 * A lab run is (seed, scenario, code) -> trace, stored under
 * labs/<id>/runs/<n>/{trace.jsonl, metrics.json}. Deterministic: the same
 * inputs give byte-identical trace lines, so A/B results are comparable.
 * Hard caps: event count, output bytes, wall clock — a runaway scenario stops
 * and the metrics record "capped": true instead of costing the game a frame.
 * Sandbox backends (Script / Wasm / QemuVM) and SimWorld plug in later; this
 * is the queue + store skeleton only (KISS: stdlib, no I/O beyond the store).
 */
public final class LabRunner {

    public static final class Caps {
        public final int maxEvents;
        public final int maxOutputBytes;
        public final long maxMillis;

        public Caps(int maxEvents, int maxOutputBytes, long maxMillis) {
            this.maxEvents = maxEvents;
            this.maxOutputBytes = maxOutputBytes;
            this.maxMillis = maxMillis;
        }

        public static Caps defaults() { return new Caps(64, 4096, 2000); }
    }

    /** A scenario: a pure function of the seed that emits trace events. */
    public interface Scenario {
        void run(long seed, Emit emit);
    }

    public interface Emit {
        void event(String kind, String detail);
    }

    private final Path root;

    public LabRunner(Path root) { this.root = root; }

    /** Run one scenario, store trace.jsonl + metrics.json, return the metrics. */
    public Map<String, Object> run(String labId, String scenario, long seed, Scenario s, Caps caps) {
        int runNo = nextRunNo(labId);
        List<String> trace = new ArrayList<>();
        final long[] bytes = {0};
        final boolean[] capped = {false};
        final long deadline = System.nanoTime() + caps.maxMillis * 1_000_000L;
        Emit emit = (kind, detail) -> {
            if (trace.size() >= caps.maxEvents || bytes[0] >= caps.maxOutputBytes
                    || System.nanoTime() > deadline) {
                capped[0] = true;
                return;
            }
            String line = "{\"i\":" + trace.size() + ",\"kind\":\"" + esc(kind)
                + "\",\"detail\":\"" + esc(detail) + "\"}";
            trace.add(line);
            bytes[0] += line.length();
        };
        s.run(seed, emit);

        Path dir = root.resolve(labId).resolve("runs").resolve(Integer.toString(runNo));
        try {
            Files.createDirectories(dir);
            Files.writeString(dir.resolve("trace.jsonl"),
                trace.isEmpty() ? "" : String.join("\n", trace) + "\n", StandardCharsets.UTF_8);
            Map<String, Object> metrics = new LinkedHashMap<>();
            metrics.put("lab", labId);
            metrics.put("scenario", scenario);
            metrics.put("seed", seed);
            metrics.put("run", runNo);
            metrics.put("events", trace.size());
            metrics.put("bytes", bytes[0]);
            metrics.put("capped", capped[0]);
            StringBuilder mj = new StringBuilder("{");
            for (Map.Entry<String, Object> e : metrics.entrySet()) {
                if (mj.length() > 1) mj.append(',');
                Object v = e.getValue();
                mj.append('"').append(e.getKey()).append("\":");
                if (v instanceof String str) mj.append('"').append(esc(str)).append('"');
                else mj.append(v);
            }
            mj.append('}');
            Files.writeString(dir.resolve("metrics.json"), mj.toString(), StandardCharsets.UTF_8);
            return metrics;
        } catch (IOException e) {
            throw new UncheckedIOException(e);
        }
    }

    /** Next run number for a lab: number of existing runs + 1 (never deletes). */
    private int nextRunNo(String labId) {
        Path runs = root.resolve(labId).resolve("runs");
        if (!Files.isDirectory(runs)) return 1;
        try (var s = Files.list(runs)) {
            return (int) s.filter(Files::isDirectory).count() + 1;
        } catch (IOException e) {
            return 1;
        }
    }

    private static String esc(String s) {
        if (s == null) return "";
        return s.replace("\\", "\\\\").replace("\"", "\\\"").replace("\n", " ");
    }
}
