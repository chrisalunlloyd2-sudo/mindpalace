package com.mindpalace.entity;

import org.joml.Vector3f;

import java.util.HashMap;
import java.util.Map;

/**
 * #467: spots a bot that is walking without getting anywhere. Pure logic, game thread only: the engine writes the
 * log line and moves the bot. One report per episode, so a stuck bot can't flood the console.
 */
public final class NpcWatchdog {
    public static final float WINDOW_S = 2.5f;  // this long without progress = stuck
    public static final float MIN_MOVE = 0.05f; // one 1/120 s step is 0.02

    private static final class Track {
        final Vector3f from;
        float still;
        boolean reported;
        Track(Vector3f p) { from = new Vector3f(p); }
    }

    private final Map<String, Track> tracks = new HashMap<>();

    /** True exactly once per stuck episode. An episode ends when the bot moves or stops walking. */
    public boolean stuck(String name, Vector3f pos, boolean walking, float dt) {
        Track t = tracks.computeIfAbsent(name, k -> new Track(pos));
        if (!walking || t.from.distance(pos) > MIN_MOVE) {
            t.from.set(pos);
            t.still = 0f;
            t.reported = false;
            return false;
        }
        t.still += dt;
        if (t.reported || t.still < WINDOW_S) return false;
        t.reported = true;
        return true;
    }
}
