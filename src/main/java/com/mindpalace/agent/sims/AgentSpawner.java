package com.mindpalace.agent.sims;

/**
 * Agent spawner (Chris, 2026-12-20, build order item 1): new players join the world
 * at runtime, one every {@link #INTERVAL_S} seconds, up to {@link #MAX_SPAWNED}.
 *
 * <p>Pure and deterministic: the game thread feeds {@code tick(dt)} and builds the body
 * for each order. Spawned players are brainless CRITIC-role walkers (KG patrol, zero SLM
 * calls), never Scouts (Scout visits become quorum proposals) and never Explorers
 * (Explorers take TODO crystals). Perf budget: base 3 bodies + 3 = 6 (HD 510 class).</p>
 *
 * <p>Off: {@code MINDPALACE_SPAWNER=0} or {@code -Dmindpalace.spawner=0}
 * (0/false/off/no, any case; the property beats the env). Default on.</p>
 */
public final class AgentSpawner {

    public static final int MAX_SPAWNED = 3;
    public static final float INTERVAL_S = 90f;

    private static final String[] NAMES = {
        "Wren", "Juno", "Atlas", "Mira", "Orin", "Tess", "Kai", "Lyra", "Bram", "Nova", "Ivo", "Sage"
    };

    /** One spawn: the name, the body's seed, and which room (index into the room list) to place it in. */
    public record SpawnOrder(String name, long seed, int roomIndex) {}

    private final long seed;
    private float clock;
    private int spawned;

    public AgentSpawner(long seed) {
        this.seed = seed;
    }

    /** Same parser as QuorumTaskSpawner.spawnEnabled: property wins; 0/false/off/no mean off. */
    public static boolean enabled(String envValue, String propValue) {
        return QuorumTaskSpawner.spawnEnabled(envValue, propValue);
    }

    /** Advance the clock; returns an order when one is due, else null. roomCount 0 = nowhere to spawn. */
    public SpawnOrder tick(float dt, int roomCount) {
        if (spawned >= MAX_SPAWNED || roomCount <= 0 || !(dt > 0f)) return null;
        clock += dt;
        if (clock < INTERVAL_S) return null;
        clock -= INTERVAL_S;
        int n = spawned++;
        java.util.Random rng = new java.util.Random(seed * 31 + n);
        int start = (int) Math.floorMod(seed, (long) NAMES.length);
        String name = "Player-" + NAMES[(start + n) % NAMES.length];
        int room = (int) Math.floorMod(seed + n, (long) roomCount);
        return new SpawnOrder(name, rng.nextLong(), room);
    }

    public int spawned() {
        return spawned;
    }
}
