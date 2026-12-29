package com.mindpalace.render;

import java.util.ArrayList;
import java.util.List;

/**
 * #466: bloom decisions as pure functions, so they can be tested headless (no GL types here).
 *
 * <p>Nothing in this class touches the screen. GameEngine and BloomEffect call it (a later, gate-bound step); the six
 * {@code bloom.*} cases in SimsHardening100 pin its behaviour.</p>
 *
 * <p>Single-writer rule (the conflict with the F9 showcase, commit 0591bd0): F9 owns the bloom threshold and blur
 * passes. A {@link Pulse} writes them only while it runs and only when showcase was off at its start; pressing F9
 * cancels it and it restores nothing; a natural end or a slow-frame abort restores exactly what it saw.</p>
 */
public final class BloomPolicy {
    private BloomPolicy() {}

    /** Pulse envelope: 1.5 s linear ramp, 5.0 s hold at the peak, 3.5 s cosine ease back = 10 s. */
    public static final double PULSE_RAMP_S = 1.5, PULSE_HOLD_S = 5.0, PULSE_EASE_S = 3.5;
    public static final double PULSE_TOTAL_S = PULSE_RAMP_S + PULSE_HOLD_S + PULSE_EASE_S;
    public static final float PULSE_PEAK = 1.0f;
    /** The F9 look while the pulse runs (threshold 0.5, two blur passes). */
    public static final float PULSE_THRESHOLD = 0.5f;
    public static final int PULSE_PASSES = 2;
    /** One source of truth with PerfGuard: above this average frame time (ms) the pulse stops. */
    public static final double PULSE_ABORT_MS = PerfGuard.DEFAULT_THRESHOLD_MS;
    /** The issue's own gate: the hall must read at least this when bloom is on and not degraded. */
    public static final float HALL_GATE = 0.4f;
    /** Mirrors GameEngine.BLOOM_HALL; the wiring step makes GameEngine read this one. */
    public static final float REGION_HALL = 0.55f;
    /** A reason is only named when the effective intensity is more than this below the region target. */
    public static final float REASON_MARGIN = 0.05f;
    /** GameEngine adds quorumFlare * 0.6 to the region intensity (gold lifts, ice dips). */
    public static final float FLARE_GAIN = 0.6f;
    private static final float EPS = 1e-6f;

    /** Pulse floor at {@code tSec} seconds after the pulse began; 0 outside (0, 10). */
    public static float pulseFloor(double tSec) {
        if (tSec <= 0.0 || tSec >= PULSE_TOTAL_S) return 0f;
        if (tSec < PULSE_RAMP_S) return (float) (PULSE_PEAK * (tSec / PULSE_RAMP_S));
        double holdEnd = PULSE_RAMP_S + PULSE_HOLD_S;
        if (tSec <= holdEnd) return PULSE_PEAK;
        double u = (tSec - holdEnd) / PULSE_EASE_S;
        return (float) (PULSE_PEAK * 0.5 * (1.0 + Math.cos(Math.PI * u)));
    }

    private static float clamp(float v, float lo, float hi) { return Math.max(lo, Math.min(hi, v)); }

    /** What updateRegionBloom lands on in steady state: preset (clamped to the hall when degraded) + flare, times the slider. */
    static float effective(float regionTarget, boolean degraded, float userScale, float flare) {
        float target = degraded ? Math.min(regionTarget, REGION_HALL) : regionTarget;
        float cur = clamp(target + flare * FLARE_GAIN, 0f, 2f);
        return clamp(cur * userScale, 0f, 2f);
    }

    /** Effective hall intensity: bloom on/off, energy degrade, the player's slider, the quorum flare (-1..+1). */
    public static float hallIntensity(boolean enabled, boolean degraded, float userScale, float flare) {
        return enabled ? effective(REGION_HALL, degraded, userScale, flare) : 0f;
    }

    /** The #466 hall gate: at least {@link #HALL_GATE}. */
    public static boolean meetsHallGate(float intensity) { return intensity >= HALL_GATE; }

    /**
     * Why the effective intensity is below the region target: "none" when it is not (within the margin), otherwise a comma list
     * in this order: ENERGY, USER_SCALE, FLARE. "FBO_FAILED" and "OFF" outrank the list.
     */
    public static String reasons(float regionTarget, boolean degraded, float userScale, float flare, boolean enabled, boolean fboFailed) {
        if (fboFailed) return "FBO_FAILED";
        if (!enabled) return "OFF";
        float eff = effective(regionTarget, degraded, userScale, flare);
        if (regionTarget - eff <= REASON_MARGIN + EPS) return "none";
        List<String> why = new ArrayList<>();
        if (degraded && regionTarget > REGION_HALL + EPS) why.add("ENERGY");
        if (userScale < 1f - EPS) why.add("USER_SCALE");
        if (flare < 0f) why.add("FLARE");
        return why.isEmpty() ? "UNEXPLAINED" : String.join(",", why);
    }

    /** True when the rolling average frame time is above the line (33.0 ms itself continues; 33.1 stops). */
    public static boolean pulseAborted(double avgFrameMs) { return avgFrameMs > PULSE_ABORT_MS; }

    /** The pulse's single-writer state. Not thread-safe: the render thread owns it. */
    public static final class Pulse {
        public enum End { NONE, DONE, ABORTED_SLOW }

        private boolean active, restore;
        private double t;
        private float prevThreshold;
        private int prevPasses;

        /** Starts only when showcase is off and no pulse is running; records the look it will have to give back. */
        public boolean begin(boolean showcaseOn, float currentThreshold, int currentPasses) {
            if (showcaseOn || active) return false;
            active = true; restore = false; t = 0.0;
            prevThreshold = currentThreshold; prevPasses = currentPasses;
            return true;
        }

        public boolean isActive() { return active; }
        public float floor() { return active ? pulseFloor(t) : 0f; }
        public float threshold() { return PULSE_THRESHOLD; }
        public int passes() { return PULSE_PASSES; }

        /** Moves the clock; a slow average stops the pulse before it advances. Returns how it ended, or NONE. */
        public End advance(double dtSec, double avgFrameMs) {
            if (!active) return End.NONE;
            if (pulseAborted(avgFrameMs)) { active = false; restore = true; return End.ABORTED_SLOW; }
            t += dtSec;
            if (t >= PULSE_TOTAL_S) { active = false; restore = true; return End.DONE; }
            return End.NONE;
        }

        /** F9 was pressed (either direction): the pulse stops writing and gives nothing back; F9 owns the look. */
        public void cancelByShowcase() { active = false; restore = false; }

        /** True after DONE or ABORTED_SLOW: the caller must put these values back. */
        public boolean mustRestore() { return restore; }
        public float restoreThreshold() { return prevThreshold; }
        public int restorePasses() { return prevPasses; }

        /** How far the live threshold may drift from what the pulse wrote and still count as untouched (float wobble, not an edit). */
        public static final float EDIT_TOLERANCE = 1e-4f;

        /**
         * What to write back for the threshold at the end. The recorded look comes back only if the live value is still the one the
         * pulse wrote; if someone else changed it meanwhile (the ESC-menu slider today, any future writer) their value stays.
         */
        public float thresholdToRestore(float liveNow) {
            return Math.abs(liveNow - PULSE_THRESHOLD) <= EDIT_TOLERANCE ? prevThreshold : liveNow;
        }

        /** Same rule for the blur passes. */
        public int passesToRestore(int liveNow) { return liveNow == PULSE_PASSES ? prevPasses : liveNow; }
    }

    /** Result of building the bloom framebuffers. */
    public static final class Init {
        public final boolean enabled;
        public final String why;
        Init(boolean enabled, String why) { this.enabled = enabled; this.why = why; }
    }

    /** Runs the builder; a failure becomes a disabled result with a reason, never an exception. */
    public static Init guardedInit(java.util.concurrent.Callable<?> build) {
        try {
            build.call();
            return new Init(true, "none");
        } catch (Exception | LinkageError e) {
            return new Init(false, "FBO_FAILED: " + e.getMessage());
        }
    }
}
