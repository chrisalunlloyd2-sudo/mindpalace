package com.mindpalace.render;

/**
 * #466: bloom decisions as pure functions, so they can be tested headless (no GL types here).
 *
 * <p>STUB (red phase): every method returns a neutral value so the six {@code bloom.*} hardening cases compile and
 * FAIL with a reason. Implemented in the next commit.</p>
 */
public final class BloomPolicy {
    private BloomPolicy() {}

    /** Pulse envelope: 1.5 s ramp, 5.0 s hold, 3.5 s cosine ease back = 10 s. */
    public static final double PULSE_RAMP_S = 1.5, PULSE_HOLD_S = 5.0, PULSE_EASE_S = 3.5;
    public static final float PULSE_PEAK = 1.0f;
    /** The F9 look while the pulse runs. */
    public static final float PULSE_THRESHOLD = 0.5f;
    public static final int PULSE_PASSES = 2;
    /** Same line as PerfGuard.DEFAULT_THRESHOLD_MS: above this average frame time the pulse stops. */
    public static final double PULSE_ABORT_MS = 33.0;
    /** The issue's own gate: the hall must read at least this when bloom is on and not degraded. */
    public static final float HALL_GATE = 0.4f;
    /** Mirrors GameEngine.BLOOM_HALL (one source after the wiring step). */
    public static final float REGION_HALL = 0.55f;
    /** A reason is only named when the effective intensity is more than this below the region target. */
    public static final float REASON_MARGIN = 0.05f;

    /** Pulse floor at {@code tSec} seconds after the pulse began; 0 outside [0, 10]. */
    public static float pulseFloor(double tSec) { return 0f; }

    /** Effective hall intensity: bloom on/off, energy degrade, the player's slider, the quorum flare (-1..+1). */
    public static float hallIntensity(boolean enabled, boolean degraded, float userScale, float flare) { return 0f; }

    public static boolean meetsHallGate(float intensity) { return false; }

    /** Why the effective intensity is below the region target: "none", or a comma list of ENERGY, USER_SCALE, FLARE; "OFF"; "FBO_FAILED". */
    public static String reasons(float regionTarget, boolean degraded, float userScale, float flare, boolean enabled, boolean fboFailed) { return ""; }

    public static boolean pulseAborted(double avgFrameMs) { return false; }

    /** The pulse's single-writer state: it owns threshold and blur passes only while it runs, and never against F9. */
    public static final class Pulse {
        public enum End { NONE, DONE, ABORTED_SLOW }

        public boolean begin(boolean showcaseOn, float currentThreshold, int currentPasses) { return false; }
        public boolean isActive() { return false; }
        public float floor() { return 0f; }
        public End advance(double dtSec, double avgFrameMs) { return End.NONE; }
        public void cancelByShowcase() { }
        public boolean mustRestore() { return false; }
        public float restoreThreshold() { return 0f; }
        public int restorePasses() { return 0; }
    }

    /** Result of building the bloom framebuffers. */
    public static final class Init {
        public final boolean enabled;
        public final String why;
        Init(boolean enabled, String why) { this.enabled = enabled; this.why = why; }
    }

    /** Runs the builder; a failure becomes a disabled result with a reason, never an exception. */
    public static Init guardedInit(java.util.concurrent.Callable<?> build) throws Exception {
        build.call();
        return new Init(true, "none");
    }
}
