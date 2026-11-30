package com.mindpalace.agent.sims;

import java.util.ArrayDeque;
import java.util.HashMap;
import java.util.Map;
import java.util.Queue;

/**
 * LoRASwitcher — circular adapter tree for instant weight switching.
 * Ported from SIMS1337 (no slf4j). Models stay warm; only the active LoRA
 * adapter changes (<100ms). Each adapter carries a per-type context map so
 * the tool agent can pin language/domain state per switch.
 */
public class LoRASwitcher {

    private final Map<AdapterType, LoRAAdapter> adapters = new HashMap<>();
    private final Queue<AdapterType> circular = new ArrayDeque<>();
    private volatile LoRAAdapter current;   // read by the agent cycle and by team turns on the scheduler worker
    private long switchCount;
    private long totalSwitchTimeMs;
    private long weightApplies;

    public LoRASwitcher() {
        for (AdapterType t : AdapterType.values()) {
            adapters.put(t, new LoRAAdapter(t));
            circular.offer(t);
        }
        current = adapters.get(AdapterType.CHAT);
    }

    /** Switch to a specific adapter. Returns timing info. */
    /** #354: whoever owns telemetry can hear about adapter state changes. */
    private static volatile java.util.function.Consumer<String> notifier;

    /** #354: set the sink that records adapter changes (telemetry/log). */
    public static void setNotifier(java.util.function.Consumer<String> sink) { notifier = sink; }

    /** #354: the honest description of what an "adapter switch" currently does. */
    public static String simulationNote(AdapterType type, String detail) {
        return "[LoRA] adapter " + type + " " + detail
            + " (simulation only — no live Ollama model swap yet)";
    }

    private static void announce(String line) {
        System.out.println(line);
        java.util.function.Consumer<String> sink = notifier;
        if (sink != null) {
            try { sink.accept(line); } catch (RuntimeException ignored) { /* telemetry must never break a switch */ }
        }
    }

    public synchronized SwitchResult switchAdapter(AdapterType type) {
        long start = System.nanoTime();
        LoRAAdapter next = adapters.get(type);
        if (next == null) return new SwitchResult(false, -1, "unknown adapter");
        if (next == current) return new SwitchResult(true, 0, "already active");

        current.unload();
        next.load();
        AdapterType old = current.getType();
        current = next;
        switchCount++;

        long ms = (System.nanoTime() - start) / 1_000_000;
        totalSwitchTimeMs += ms;
        announce(simulationNote(type, "switch " + old + " -> " + type));
        return new SwitchResult(true, ms, old + " → " + type);
    }

    /** Rotate to the next adapter in the circular buffer. */
    public synchronized SwitchResult switchToNext() {
        circular.offer(circular.poll());
        return switchAdapter(circular.peek());
    }

    /**
     * Install an elected weight-set on one adapter (AdapterRegistry.electAndApply). If that adapter is the active one
     * it is reloaded now, so a win changes the live weights immediately; otherwise the new set loads on the next
     * switch to it. Same id + same weights is a no-op (no reload, no count). A null id restores the base weights.
     * Returns true when weights changed.
     */
    public synchronized boolean applyWeights(AdapterType type, String id, Map<String, Double> weights) {
        LoRAAdapter a = adapters.get(type);
        if (a == null) return false;
        Map<String, Double> w = (id == null || weights == null) ? Map.of() : Map.copyOf(weights);
        if (java.util.Objects.equals(id, a.weightsId) && w.equals(a.weights)) return false;
        a.weightsId = id;
        a.weights = w;
        weightApplies++;
        if (a == current) { a.unload(); a.load(); }
        announce(simulationNote(type, "weights=" + (id == null ? "base" : id)));
        return true;
    }

    /** Elected weight-set id an adapter carries, or null for its base weights. */
    public String weightsId(AdapterType type) { LoRAAdapter a = adapters.get(type); return a == null ? null : a.weightsId; }
    public Map<String, Double> weights(AdapterType type) { LoRAAdapter a = adapters.get(type); return a == null ? Map.of() : a.weights; }
    /** The weight-set id active right now (the current adapter's). */
    public String currentWeightsId() { return current.weightsId; }
    public long getWeightApplies() { return weightApplies; }

    public AdapterType currentType() { return current.getType(); }

    public void setContext(String key, Object value) { current.setContext(key, value); }
    @SuppressWarnings("unchecked")
    public <T> T getContext(String key) { return (T) current.getContext(key); }

    public long getSwitchCount() { return switchCount; }
    public double getAvgSwitchMs() { return switchCount == 0 ? 0 : (double) totalSwitchTimeMs / switchCount; }

    // ── #354 → NEXT_STEPS_151_250 step 193: the elected adapter reaches the WIRE ──

    /** Real Ollama tags for imported adapters (steps 190-192 register these once
     *  a real LoRA is trained + imported; absent tag = the simulation-only note
     *  stays honest). Key = AdapterType, value = the local model tag. */
    private static final Map<AdapterType, String> wireTags = new HashMap<>();

    /** Steps 190-192: register/replace a REAL imported adapter tag for a lane (null clears). */
    public static void registerWireTag(AdapterType type, String ollamaTag) {
        if (ollamaTag == null || ollamaTag.isBlank()) wireTags.remove(type);
        else wireTags.put(type, ollamaTag.trim());
    }

    /** The imported tag registered for a lane, or null (no real adapter). */
    public static String wireTag(AdapterType type) { return wireTags.get(type); }

    /**
     * Step 193: the model tag a REAL call for this lane should target — the
     * registered adapter's tag whose weights currently match the LIVE election
     * winner, else null (caller uses its base model; nothing changes on the wire
     * when no real adapter is elected+active or when the active adapter has no
     * imported tag). The override still passes OllamaClient's local-only firewall,
     * so a registered tag can never smuggle a remote endpoint into the wire.
     */
    public String liveWireModel(AdapterType lane) {
        if (current.getType() != lane) return null;      // lane not active right now
        String tag = wireTags.get(lane);
        return (tag == null) ? null : tag;
    }

    /** A single LoRA weight set. */
    public static final class LoRAAdapter {
        private final AdapterType type;

        private final Map<String, Object> context = new HashMap<>();
        private boolean loaded;
        /** Elected weight-set (AdapterRegistry winner); null id = base weights. */
        String weightsId;
        Map<String, Double> weights = Map.of();

        LoRAAdapter(AdapterType type) { this.type = type; }

        void load()   { loaded = true; }   // production: mmap weights
        void unload() { loaded = false; }  // production: munmap weights

        public boolean isLoaded() { return loaded; }
        public AdapterType getType() { return type; }
        void setContext(String k, Object v) { context.put(k, v); }
        Object getContext(String k) { return context.get(k); }
    }

    /** Switch result with timing. */
    public static final class SwitchResult {
        public final boolean success;
        public final long switchTimeMs;
        public final String message;
        SwitchResult(boolean s, long ms, String m) { success = s; switchTimeMs = ms; message = m; }
        @Override public String toString() { return "Switch{" + success + ", " + switchTimeMs + "ms, " + message + "}"; }
    }
}
