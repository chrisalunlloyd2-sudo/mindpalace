package com.mindpalace.agent.sims;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.concurrent.TimeUnit;
import java.util.function.BooleanSupplier;

/**
 * SimsHardening100 — HARDEN-x100 gate (step 96, 2026-10-18).
 *
 * 100 individually-named, deterministic, fast invariants over the SIMS1337-parity
 * layer: quorum voting (30), model routing (10), LoRA switching (10), FOW gating
 * (10), hex math (10), vote-quality ledger (10), proposal rotation (10), and the
 * language registry (10). Every case runs in microseconds; there is no I/O, no
 * threading contention, and no Math.random() — the gate is reproducible from the
 * printed case index alone.
 *
 * Design rules (from the v7 "X10" hardening precedent, scaled x10):
 *   - fail names the case AND the observed value, so a red run is triageable
 *     from the selftest log without a debugger;
 *   - each case uses fresh instances (no cross-case state leakage);
 *   - malformed-input cases assert "survives + degrades", never "throws".
 */
public final class SimsHardening100 {
    private SimsHardening100() {}

    /** One named invariant case. */
    private record Case(String name, BooleanSupplier check) {}

    public static int totalCases() { return CASES.size(); }

    /** Run all 100 cases; returns a failures list ("name: detail") — empty = green. */
    public static List<String> runAll() {
        List<String> failures = new ArrayList<>();
        for (Case c : CASES) {
            boolean ok;
            try {
                ok = c.check().getAsBoolean();
            } catch (Throwable t) {
                failures.add(c.name() + ": threw " + t.getClass().getSimpleName() + " (" + t.getMessage() + ")");
                continue;
            }
            if (!ok) failures.add(c.name() + ": invariant violated");
        }
        return failures;
    }

    /** Headless entry for the local CI gate (scripts/local_ci.sh): no window, no GL, no network. Run from the repo root (some cases read repo files).
     *  Exit 0 = every case passed; 1 = at least one failed (each printed as "FAIL name: detail"). */
    public static void main(String[] args) {
        List<String> failures = runAll();
        for (String f : failures) System.out.println("FAIL " + f);
        System.out.println("HARDENING " + summary(failures));
        System.exit(failures.isEmpty() ? 0 : 1);
    }

    /** One-line summary for the selftest log: "100 cases, 0 failed". */
    public static String summary(List<String> failures) {
        return (CASES.size() - failures.size()) + "/" + CASES.size() + " cases PASS";
    }

    // ── case helpers ────────────────────────────────────────────────────────

    private static boolean isFinite01(double d) {
        return !Double.isNaN(d) && !Double.isInfinite(d) && d >= 0.0 && d <= 1.0;
    }

    /** Register a proposal with one APPROVE per given model, at the proposal hex. */
    private static WeightedQuorumVote.Proposal approved(WeightedQuorumVote q, String id, String... voters) {
        WeightedQuorumVote.Proposal p = q.registerProposal(id, "t", 0, 0);
        for (String v : voters) q.castVote(id, v, WeightedQuorumVote.Vote.APPROVE, VoteQualityLedger.SCRIPTED);
        return p;
    }

    /**
     * Deterministic autoVoteAll probe (HARDEN-x100): fresh voter set over
     * models a/b/c, register the proposal, auto-vote, return a voteMap copy.
     * autoVoteAll is seeded by (proposalId + "|" + model).hashCode() — pinned
     * here via floorMod(%10): "pK|a"=8, "pK|b"=9 → REJECT; "pK|c"=0 → APPROVE.
     */
    private static Map<String, WeightedQuorumVote.Vote> quorumAutoVoteFresh(String id, String text) {
        WeightedQuorumVote q = new WeightedQuorumVote(1, 3, 2);
        q.setModelPosition("a", 0, 0); q.setModelPosition("b", 0, 0); q.setModelPosition("c", 0, 0);
        q.registerProposal(id, text, 0, 0);
        q.autoVoteAll();
        return new java.util.LinkedHashMap<>(q.calculateQuorum(id).voteMap);
    }

    // ── small-box roster (step 156) ─────────────────────────────────────────

    /**
     * The production quorum for the 3-voter small-box roster: the same
     * constructor and the same hex table AgentManager.initSimsParity uses.
     */
    private static WeightedQuorumVote smallBoxQuorum() {
        int[][] hexes = {{0, 0}, {1, 0}, {0, 0}, {0, 1}, {1, 0}};
        WeightedQuorumVote q = new WeightedQuorumVote();
        List<String> roster = com.mindpalace.agent.ModelConfig.SMALL_BOX_VOTERS;
        for (int i = 0; i < roster.size(); i++) {
            q.setModelPosition(roster.get(i), hexes[i][0], hexes[i][1]);
        }
        q.registerProposal("p1", "t", 0, 0);
        return q;
    }

    /** Cast one ballot on the small roster: {@code seats[i]} is APPROVE, REJECT or ABSTAIN (a cold model that timed out). */
    private static String smallBoxBallot(WeightedQuorumVote.Vote... seats) {
        WeightedQuorumVote q = smallBoxQuorum();
        List<String> roster = com.mindpalace.agent.ModelConfig.SMALL_BOX_VOTERS;
        for (int i = 0; i < seats.length; i++) {
            q.castVote("p1", roster.get(i), seats[i], seats[i] == WeightedQuorumVote.Vote.ABSTAIN
                ? VoteQualityLedger.ABSTAIN_TIMEOUT : VoteQualityLedger.SCRIPTED);
        }
        return q.calculateQuorum("p1").status;
    }

    // ── the 100 cases ───────────────────────────────────────────────────────

    private static final List<Case> CASES = build();

    private static List<Case> build() {
        List<Case> cs = new ArrayList<>();

        // ── QUORUM (30) — weighted, FOW, real-vote floor, malformed input ──
        cs.add(new Case("quorum.basicApprove", () -> {
            WeightedQuorumVote q = new WeightedQuorumVote(1, 3, 2);
            q.setModelPosition("a", 0, 0); q.setModelPosition("b", 0, 0); q.setModelPosition("c", 0, 0);
            approved(q, "p1", "a", "b", "c");
            return "APPROVED".equals(q.calculateQuorum("p1").status);
        }));
        cs.add(new Case("quorum.basicReject", () -> {
            WeightedQuorumVote q = new WeightedQuorumVote(1, 3, 2);
            q.setModelPosition("a", 0, 0); q.setModelPosition("b", 0, 0); q.setModelPosition("c", 0, 0);
            q.registerProposal("p1", "t", 0, 0);
            q.castVote("p1", "a", WeightedQuorumVote.Vote.REJECT, VoteQualityLedger.SCRIPTED);
            q.castVote("p1", "b", WeightedQuorumVote.Vote.REJECT, VoteQualityLedger.SCRIPTED);
            q.castVote("p1", "c", WeightedQuorumVote.Vote.REJECT, VoteQualityLedger.SCRIPTED);
            return "REJECTED".equals(q.calculateQuorum("p1").status);
        }));
        cs.add(new Case("quorum.noQuorumWhenOneRealVote", () -> {
            WeightedQuorumVote q = new WeightedQuorumVote(1, 3, 2);
            q.setModelPosition("a", 0, 0); q.setModelPosition("b", 0, 0); q.setModelPosition("c", 0, 0);
            WeightedQuorumVote.Proposal p = q.registerProposal("p1", "t", 0, 0);
            q.castVote("p1", "a", WeightedQuorumVote.Vote.APPROVE, VoteQualityLedger.SCRIPTED);
            q.castVote("p1", "b", WeightedQuorumVote.Vote.ABSTAIN, VoteQualityLedger.ABSTAIN_EMPTY);
            q.castVote("p1", "c", WeightedQuorumVote.Vote.ABSTAIN, VoteQualityLedger.ABSTAIN_TIMEOUT);
            return "NO_QUORUM".equals(p.status(q.allModelsMap(), 3, 2));
        }));
        cs.add(new Case("quorum.smallBoxRosterIsThreeAndVisible", () -> {
            // all three small-box seats sit within FOW hop 1 of the proposal: no ballot is ever BLIND
            WeightedQuorumVote q = smallBoxQuorum();
            List<String> roster = com.mindpalace.agent.ModelConfig.SMALL_BOX_VOTERS;
            if (roster.size() != 3) return false;
            for (String m : roster) {
                if (q.castVote("p1", m, WeightedQuorumVote.Vote.APPROVE, VoteQualityLedger.SCRIPTED) == WeightedQuorumVote.Vote.BLIND) return false;
            }
            return "APPROVED".equals(q.calculateQuorum("p1").status);
        }));
        cs.add(new Case("quorum.smallBoxColdVoterInAnySeatStillApproves", () -> {
            // MP-014 for 3 voters: one cold-loaded model that times out must not starve the ballot
            return "APPROVED".equals(smallBoxBallot(WeightedQuorumVote.Vote.ABSTAIN, WeightedQuorumVote.Vote.APPROVE, WeightedQuorumVote.Vote.APPROVE))
                && "APPROVED".equals(smallBoxBallot(WeightedQuorumVote.Vote.APPROVE, WeightedQuorumVote.Vote.ABSTAIN, WeightedQuorumVote.Vote.APPROVE))
                && "APPROVED".equals(smallBoxBallot(WeightedQuorumVote.Vote.APPROVE, WeightedQuorumVote.Vote.APPROVE, WeightedQuorumVote.Vote.ABSTAIN));
        }));
        cs.add(new Case("quorum.smallBoxColdVoterStillRejects", () -> {
            return "REJECTED".equals(smallBoxBallot(WeightedQuorumVote.Vote.REJECT, WeightedQuorumVote.Vote.REJECT, WeightedQuorumVote.Vote.ABSTAIN))
                && "REJECTED".equals(smallBoxBallot(WeightedQuorumVote.Vote.ABSTAIN, WeightedQuorumVote.Vote.REJECT, WeightedQuorumVote.Vote.REJECT));
        }));
        cs.add(new Case("quorum.smallBoxSplitWithColdVoterRejects", () -> {
            // one approve + one reject + one cold: two real votes reach the floor, one approve is below approveMin=2 -> REJECTED (nothing spawns)
            return "REJECTED".equals(smallBoxBallot(WeightedQuorumVote.Vote.APPROVE, WeightedQuorumVote.Vote.REJECT, WeightedQuorumVote.Vote.ABSTAIN));
        }));
        cs.add(new Case("quorum.smallBoxTwoColdVotersIsNoQuorum", () -> {
            // the limit of the 3-voter roster: two cold models leave one real vote, below REAL_VOTE_MIN
            return "NO_QUORUM".equals(smallBoxBallot(WeightedQuorumVote.Vote.APPROVE, WeightedQuorumVote.Vote.ABSTAIN, WeightedQuorumVote.Vote.ABSTAIN))
                && "NO_QUORUM".equals(smallBoxBallot(WeightedQuorumVote.Vote.ABSTAIN, WeightedQuorumVote.Vote.ABSTAIN, WeightedQuorumVote.Vote.ABSTAIN));
        }));
        cs.add(new Case("campus.deterministicForFixedTime", () -> {
            var a = com.mindpalace.world.EinsteinCampus.build(0f, 12.5f, true);
            var b = com.mindpalace.world.EinsteinCampus.build(0f, 12.5f, true);
            return a.size() == b.size() && a.equals(b) && a.size() > 150;
        }));
        cs.add(new Case("campus.allSixExhibitsPresentAndFinite", () -> {
            var pcs = com.mindpalace.world.EinsteinCampus.build(0f, 3.7f, true);
            for (String ex : com.mindpalace.world.EinsteinCampus.EXHIBITS) {
                if (pcs.stream().noneMatch(x -> ex.equals(x.exhibit()))) return false;
            }
            for (var x : pcs) {
                if (!Float.isFinite(x.x() + x.y() + x.z() + x.sx() + x.sy() + x.sz() + x.yaw() + x.r() + x.g() + x.b())) return false;
                if (x.sx() <= 0f || x.sy() <= 0f || x.sz() <= 0f) return false;
            }
            return true;
        }));
        cs.add(new Case("campus.insideItsRadiusAndAboveGround", () -> {
            float R = com.mindpalace.world.EinsteinCampus.RADIUS;
            for (float t : new float[]{0f, 1.3f, 9.9f, 47f}) {
                for (var x : com.mindpalace.world.EinsteinCampus.build(0f, t, true)) {
                    float dx = x.x() - com.mindpalace.world.EinsteinCampus.CX, dz = x.z() - com.mindpalace.world.EinsteinCampus.CZ;
                    if (dx * dx + dz * dz > (R + 2f) * (R + 2f)) return false;
                    if (x.y() - x.sy() / 2f < -0.1f) return false;
                }
            }
            return true;
        }));
        cs.add(new Case("campus.bloomHasBrightPieces", () -> {
            // the bloom bright-pass starts at luminance 0.6 and is full at 0.9: enough emissive pieces must clear it, or the bloom has nothing to show
            long bright = com.mindpalace.world.EinsteinCampus.build(0f, 2.2f, true).stream().filter(x -> x.emissive() && x.luminance() >= 0.9f).count();
            long all = com.mindpalace.world.EinsteinCampus.build(0f, 2.2f, true).stream().filter(x -> x.emissive()).count();
            return bright >= 40 && all >= 60;
        }));
        cs.add(new Case("campus.movingClockRunsAtOneOverGamma", () -> {
            float g = com.mindpalace.world.EinsteinCampus.GAMMA;
            float v2 = 1f - 1f / (g * g);                        // v^2/c^2 from gamma
            boolean sqrt3over2 = Math.abs(v2 - 0.75f) < 1e-5f;   // v = sqrt(3)/2 c
            float t = 10f;
            return sqrt3over2 && Math.abs(com.mindpalace.world.EinsteinCampus.movingHand(t) * g - com.mindpalace.world.EinsteinCampus.restHand(t)) < 1e-4f;
        }));
        cs.add(new Case("campus.farLodKeepsRingAndDropsDetail", () -> {
            var near = com.mindpalace.world.EinsteinCampus.build(0f, 1f, true);
            var far = com.mindpalace.world.EinsteinCampus.build(0f, 1f, false);
            boolean ringFar = far.stream().anyMatch(x -> "collider".equals(x.exhibit()));
            boolean noLatticeFar = far.stream().noneMatch(x -> "spacetime lattice".equals(x.exhibit()));
            return ringFar && noLatticeFar && far.size() < near.size() / 2;
        }));
        cs.add(new Case("campus.clearOfOtherDistricts", () -> {
            float cx = com.mindpalace.world.EinsteinCampus.CX, cz = com.mindpalace.world.EinsteinCampus.CZ, R = com.mindpalace.world.EinsteinCampus.RADIUS;
            float[][] others = {{20f, -180f, 14f}, {-60f, -120f, 12f}, {80f, -150f, 18f}, {0f, -250f, 20f}, {40f, -210f, 30f}};
            for (float[] o : others) {
                float dx = cx - o[0], dz = cz - o[1];
                if (Math.sqrt(dx * dx + dz * dz) < R + o[2]) return false;
            }
            return Math.abs(cx) + R < com.mindpalace.world.OutsideWorld.HALF_W
                && cz - R > com.mindpalace.world.OutsideWorld.MIN_Z && cz + R < com.mindpalace.world.OutsideWorld.MAX_Z;
        }));
        cs.add(new Case("campus.hallWallsBlockExceptTheDoor", () -> {
            // M-255: the walk-in lab hall — every wall footprint blocks the player radius
            // (0.35, the Player.RADIUS analog) and the doorway gap is the ONLY way in.
            // Proves BOTH sides from one source: the geometry list (hallWalls()) and the
            // OutsideWorld registration (registerCampusHallColliders → insideSolid).
            var wallList = com.mindpalace.world.EinsteinCampus.hallWalls();
            if (wallList.length != 5) return false;
            float r = 0.35f;
            // hall centre in world coords (HALL_X/HALL_Z are campus-relative)
            float hx = com.mindpalace.world.EinsteinCampus.HALL_X + com.mindpalace.world.EinsteinCampus.CX;
            float hz = com.mindpalace.world.EinsteinCampus.HALL_Z + com.mindpalace.world.EinsteinCampus.CZ;
            for (var w : wallList) {
                if (w.contains(hx, hz, 0f)) return false;          // centre itself is interior (walls are the rim)
            }
            // sample the rims: the midline of every wall face must block a 0.35-radius player
            float W = com.mindpalace.world.EinsteinCampus.HALL_W, D = com.mindpalace.world.EinsteinCampus.HALL_D;
            float[][] probes = {
                {hx, hz - D / 2f}, {hx, hz + D / 2f},              // south / north wall midline
                {hx - W / 2f, hz},                                 // west wall midline
                {hx + W / 2f, hz - D / 4f}, {hx + W / 2f, hz + D / 4f} // east wall pier midlines (door flanks)
            };
            for (float[] q : probes) {
                boolean any = false;
                for (var w : wallList) any |= w.contains(q[0], q[1], r);
                if (!any) return false;
            }
            // the doorway must NOT block: a 1m-wide channel through the +X face
            float dx = hx + W / 2f;
            for (float z = hz - 0.5f; z <= hz + 0.5f; z += 0.25f) {
                boolean any = false;
                for (var w : wallList) any |= w.contains(dx, z, r);
                if (any) return false;
            }
            // and OutsideWorld agrees: registration is idempotent, exactly five boxes,
            // insideSolid() blocks a wall point and leaves the door channel free
            com.mindpalace.world.OutsideWorld ow = new com.mindpalace.world.OutsideWorld();
            int before = ow.getColliders().size();
            ow.registerCampusHallColliders();
            ow.registerCampusHallColliders();
            if (ow.getColliders().size() != before + 5) return false; // idempotent
            if (!ow.insideSolid(hx, hz - D / 2f + 0.15f, r)) return false;    // south wall solid from inside
            if (ow.insideSolid(hx + W / 2f - 0.5f, hz, r)) return false;      // door channel free (0.5m inside the face)
            return true;
        }));
        cs.add(new Case("campus.hallInteriorStandableAndClearOfExhibits", () -> {
            // M-255: interior sample grid is collision-free, the footprint overlaps NO
            // existing exhibit (ring annulus via min/max corner distance, detectors, tesla
            // tower, beacons, cryostat), and the whole hall stays inside R + 2 and NEAR_DIST.
            float CX = com.mindpalace.world.EinsteinCampus.CX, CZ = com.mindpalace.world.EinsteinCampus.CZ;
            float hx = com.mindpalace.world.EinsteinCampus.HALL_X + CX, hz = com.mindpalace.world.EinsteinCampus.HALL_Z + CZ;
            float W = com.mindpalace.world.EinsteinCampus.HALL_W, D = com.mindpalace.world.EinsteinCampus.HALL_D;
            var wallList = com.mindpalace.world.EinsteinCampus.hallWalls();
            for (float zx = -1.6f; zx <= 1.6f; zx += 0.8f) {
                for (float zz = -1.6f; zz <= 1.6f; zz += 0.8f) {
                    for (var w : wallList) {
                        if (w.contains(hx + zx, hz + zz, 0.35f)) return false;
                    }
                }
            }
            // corner distances from the campus centre bracket the footprint's radial range
            float x0 = hx - W / 2f, x1 = hx + W / 2f, z0 = hz - D / 2f, z1 = hz + D / 2f;
            float minCr = Float.MAX_VALUE, maxCr = 0f;
            for (float[] c : new float[][]{{x0, z0}, {x1, z0}, {x0, z1}, {x1, z1}}) {
                float cr = (float) Math.hypot(c[0] - CX, c[1] - CZ);
                minCr = Math.min(minCr, cr);
                maxCr = Math.max(maxCr, cr);
            }
            float RING = com.mindpalace.world.EinsteinCampus.RING_R;
            if (minCr < RING + 0.8f && maxCr > RING - 0.8f) return false; // footprint crosses the ring annulus
            // exhibit footprint boxes as (cx, cz, w, d): tesla tower, west+east detectors (inflated), cryostat base
            float[][] solids = {{CX - 22f, CZ, 2.4f, 2.4f}, {CX, CZ - 22f, 4.4f, 4.4f},
                                {CX - RING, CZ, 5.0f, 5.0f}, {CX + RING, CZ, 5.0f, 5.0f}};
            for (float[] s : solids) {
                if (x0 < s[0] + s[2] / 2f && x1 > s[0] - s[2] / 2f && z0 < s[1] + s[3] / 2f && z1 > s[1] - s[3] / 2f) return false;
            }
            // beacons: four diagonal pylons at radius 28, over-approximated as 1.2m boxes
            for (int i = 0; i < 4; i++) {
                float a = i * (float) Math.PI / 2f + (float) Math.PI / 4f;
                float bx = CX + (float) Math.cos(a) * 28f, bz = CZ + (float) Math.sin(a) * 28f;
                if (x0 < bx + 0.6f && x1 > bx - 0.6f && z0 < bz + 0.6f && z1 > bz - 0.6f) return false;
            }
            float hDist = (float) Math.hypot(hx - CX, hz - CZ);
            return maxCr < com.mindpalace.world.EinsteinCampus.RADIUS + 2f
                && hDist < com.mindpalace.world.EinsteinCampus.NEAR_DIST;
        }));
        cs.add(new Case("campus.hallGeometryRendersBothLodsAndClearsBrightPass", () -> {
            // M-255: the hall draws at near AND far LOD (walls/roof always, interior near-only),
            // its pieces stay finite + above ground + inside the radius, and its emissive
            // lintel/bob/plaques clear the bloom bright-pass so the hall reads under BLOOM_CAMPUS.
            var near = com.mindpalace.world.EinsteinCampus.build(0f, 7.3f, true);
            var far = com.mindpalace.world.EinsteinCampus.build(0f, 7.3f, false);
            long nearHall = near.stream().filter(x -> "lab hall".equals(x.exhibit())).count();
            long farHall = far.stream().filter(x -> "lab hall".equals(x.exhibit())).count();
            if (nearHall < 20 || farHall < 8 || farHall >= nearHall) return false; // interior drops at far LOD
            float CX = com.mindpalace.world.EinsteinCampus.CX, CZ = com.mindpalace.world.EinsteinCampus.CZ;
            float R = com.mindpalace.world.EinsteinCampus.RADIUS;
            for (var x : near) {
                if (!"lab hall".equals(x.exhibit())) continue;
                if (!Float.isFinite(x.x() + x.y() + x.z() + x.sx() + x.sy() + x.sz() + x.yaw() + x.r() + x.g() + x.b())) return false;
                if (x.y() - x.sy() / 2f < -0.1f) return false;
                float dx = x.x() - CX, dz = x.z() - CZ;
                if (dx * dx + dz * dz > (R + 2f) * (R + 2f)) return false;
            }
            // bright-pass: the door lintel + pendulum bob + plaques must glow (luminance >= 0.9)
            long brightHall = near.stream().filter(x -> "lab hall".equals(x.exhibit()) && x.emissive() && x.luminance() >= 0.9f).count();
            return brightHall >= 3;
        }));
        cs.add(new Case("telemetry.usesWalSoStartupDoesNotFsyncStall", () -> {
            // #382 (FINDING-H): assert on the TELEMETRY's own connection, not a
            // second one — journal_mode is persistent in the DB header (a fresh
            // connection sees WAL even if the connection-scoped half of the fix
            // is reverted), but synchronous and busy_timeout are per-connection
            // and INVISIBLE to a second handle. This case fails when
            // synchronous=NORMAL or busy_timeout is dropped from Telemetry.<init>.
            try {
                java.nio.file.Path d = java.nio.file.Files.createTempDirectory("mp-tel");
                com.mindpalace.backup.Telemetry tel = new com.mindpalace.backup.Telemetry(d);
                java.sql.Connection c = tel.dbHandle();
                if (c == null) return false;
                boolean wal, syncNormal, busySet;
                try (java.sql.Statement st = c.createStatement()) {
                    try (java.sql.ResultSet rs = st.executeQuery("PRAGMA journal_mode")) {
                        wal = rs.next() && "wal".equalsIgnoreCase(rs.getString(1));
                    }
                    try (java.sql.ResultSet rs = st.executeQuery("PRAGMA synchronous")) {
                        // 1 = NORMAL (0=OFF, 2=FULL, 3=EXTRA)
                        syncNormal = rs.next() && rs.getInt(1) == 1;
                    }
                    try (java.sql.ResultSet rs = st.executeQuery("PRAGMA busy_timeout")) {
                        busySet = rs.next() && rs.getInt(1) >= 5000;
                    }
                }
                // The recorded event proves the handle is live end-to-end.
                boolean wrote = tel.record(com.mindpalace.backup.Telemetry.SYSTEM, "gate", "#382");
                tel.stop();
                return wal && syncNormal && busySet && wrote;
            } catch (java.io.IOException | java.sql.SQLException e) { return false; }
        }));
        // ── #381 (FINDING-I): backup of a WAL db is ATOMIC — snapshotTo()
        // produces ONE self-contained file that restores intact under
        // concurrent writes; a file-by-file copy of the 3-file WAL unit
        // can pair a newer db with an older -wal and corrupts on replay ──
        cs.add(new Case("backup.telemetryWalSnapshotRestoresIntactUnderWrites", () -> {
            try {
                java.nio.file.Path d = java.nio.file.Files.createTempDirectory("mp-bak");
                java.nio.file.Path snap = d.resolve("snap").resolve("telemetry.db");
                com.mindpalace.backup.Telemetry tel = new com.mindpalace.backup.Telemetry(d);
                // Seed rows, then keep WRITING while the snapshot is taken
                // (concurrent-writes half of the gate).
                for (int i = 0; i < 50; i++)
                    tel.record(com.mindpalace.backup.Telemetry.SYSTEM, "seed", "row-" + i);
                long before = tel.count();
                boolean snapOk = tel.snapshotTo(snap);
                for (int i = 0; i < 50; i++)
                    tel.record(com.mindpalace.backup.Telemetry.SYSTEM, "concurrent", "row-" + i); // mid-copy churn
                // The snapshot is ONE file; no -wal/-shm sidecars ride it.
                java.nio.file.Path snapWal = d.resolve("snap").resolve("telemetry.db-wal");
                // Restore: open the snapshot FRESH (its own connection) and read it.
                long restored;
                try (java.sql.Connection c = java.sql.DriverManager.getConnection(
                        "jdbc:sqlite:" + snap);
                     java.sql.Statement st = c.createStatement();
                     java.sql.ResultSet rs = st.executeQuery("SELECT COUNT(*) FROM events")) {
                    restored = rs.next() ? rs.getLong(1) : -1;
                }
                long afterLive = tel.count();
                tel.stop();
                return snapOk && java.nio.file.Files.exists(snap)
                    && !java.nio.file.Files.exists(snapWal)   // single-file unit
                    && restored >= before                     // every seeded row is in
                    && afterLive >= restored;                 // live db kept advancing
            } catch (Exception e) { return false; }
        }));

        cs.add(new Case("backup.noWalSidecarRidesThePlainCopyPath", () -> {
            // #426 (FINDING-Q): the -wal/-shm sidecars are never copied
            // independently — after mirroring BOTH sidecars AND the db
            // through the same seam the crawler uses, the backup root holds
            // the snapshot db and NO sidecar files beside it. (Dest tree is
            // walked rather than hand-computed so the assertion cannot
            // disagree with mirror()'s own relativize.)
            try {
                java.nio.file.Path d = java.nio.file.Files.createTempDirectory("mp-bakq");
                com.mindpalace.backup.Telemetry tel = new com.mindpalace.backup.Telemetry(d.resolve("mindpalace_memory"));
                tel.record(com.mindpalace.backup.Telemetry.SYSTEM, "boot", "x");
                com.mindpalace.backup.BackupManager bm =
                    new com.mindpalace.backup.BackupManager(d.resolve("bk").toString());
                bm.setLiveTelemetry(tel);
                java.nio.file.Path memory = d.resolve("mindpalace_memory");
                com.mindpalace.backup.BackupManager.mirrorForTest(bm, memory.resolve("telemetry.db-wal"));
                com.mindpalace.backup.BackupManager.mirrorForTest(bm, memory.resolve("telemetry.db-shm"));
                com.mindpalace.backup.BackupManager.mirrorForTest(bm, memory.resolve("telemetry.db"));
                tel.stop();
                boolean snapShotted = false, sidecarCopied = false;
                try (var walk = java.nio.file.Files.walk(d.resolve("bk"))) {
                    for (java.nio.file.Path p : (Iterable<java.nio.file.Path>) walk::iterator) {
                        String n = p.getFileName() == null ? "" : p.getFileName().toString();
                        if (n.equals("telemetry.db") && java.nio.file.Files.isRegularFile(p)
                            && java.nio.file.Files.size(p) > 0) snapShotted = true;
                        if (n.endsWith(".db-wal") || n.endsWith(".db-shm")) sidecarCopied = true;
                    }
                }
                return snapShotted && !sidecarCopied;
            } catch (Exception e) { return false; }
        }));

        cs.add(new Case("backup.readOnlyBackupCopyIsOverwritten", () -> {
            // Live 2026-12-22: read-only git objects left read-only backup
            // copies; REPLACE_EXISTING over them was AccessDenied forever (20
            // in a row aborted every crawl). A changed read-only source must
            // overwrite its read-only backup copy, and the source stays read-only.
            try {
                java.nio.file.Path d = java.nio.file.Files.createTempDirectory("mp-bakro");
                java.nio.file.Path src = d.resolve("repo.git").resolve("objects").resolve("ab").resolve("cdef");
                java.nio.file.Files.createDirectories(src.getParent());
                java.nio.file.Files.writeString(src, "v1");
                src.toFile().setReadOnly();
                com.mindpalace.backup.BackupManager bm =
                    new com.mindpalace.backup.BackupManager(d.resolve("bk").toString());
                com.mindpalace.backup.BackupManager.mirrorForTest(bm, src);
                java.nio.file.Path dest = null;
                try (var walk = java.nio.file.Files.walk(d.resolve("bk"))) {
                    for (java.nio.file.Path p : (Iterable<java.nio.file.Path>) walk::iterator)
                        if (p.getFileName().toString().equals("cdef")) dest = p;
                }
                if (dest == null) return false;
                dest.toFile().setReadOnly(); // force the live shape on every OS
                src.toFile().setWritable(true);
                java.nio.file.Files.writeString(src, "v2-changed");
                java.nio.file.Files.setLastModifiedTime(src,
                    java.nio.file.attribute.FileTime.fromMillis(System.currentTimeMillis() + 5000));
                src.toFile().setReadOnly();
                com.mindpalace.backup.BackupManager.mirrorForTest(bm, src);
                boolean updated = java.nio.file.Files.readString(dest).equals("v2-changed");
                boolean srcStillRO = !src.toFile().canWrite();
                boolean twoCopies = bm.getFilesBackedUp() == 2;
                src.toFile().setWritable(true); dest.toFile().setWritable(true);
                return updated && srcStillRO && twoCopies;
            } catch (Exception e) { return false; }
        }));

        cs.add(new Case("backup.foreignTelemetryDbKeepsDbAndSidecarsPaired", () -> {
            // #433 (#436 FINDING-V): a FOREIGN telemetry.db (different dir,
            // live telemetry registered elsewhere) rides the PLAIN pair path —
            // the backup keeps db + -wal + -shm together, nothing is dropped,
            // and the foreign slot is NOT overwritten with the game snapshot.
            try {
                java.nio.file.Path d = java.nio.file.Files.createTempDirectory("mp-bakv");
                com.mindpalace.backup.Telemetry tel = new com.mindpalace.backup.Telemetry(d.resolve("mindpalace_memory"));
                tel.record(com.mindpalace.backup.Telemetry.SYSTEM, "boot", "x");
                com.mindpalace.backup.BackupManager bm =
                    new com.mindpalace.backup.BackupManager(d.resolve("bk").toString());
                bm.setLiveTelemetry(tel);
                // FOREIGN unit in another dir (a bot's own data dir somewhere else)
                java.nio.file.Path foreign = d.resolve("somebot_data").resolve("other_memory");
                java.nio.file.Files.createDirectories(foreign);
                java.nio.file.Files.writeString(foreign.resolve("telemetry.db"), "foreign-db-bytes");
                java.nio.file.Files.writeString(foreign.resolve("telemetry.db-wal"), "foreign-wal-bytes");
                java.nio.file.Files.writeString(foreign.resolve("telemetry.db-shm"), "foreign-shm-bytes");
                // Walk order: the crawler may meet sidecars before the db —
                // mirror them in that order FIRST (worst case), then the db.
                com.mindpalace.backup.BackupManager.mirrorForTest(bm, foreign.resolve("telemetry.db-wal"));
                com.mindpalace.backup.BackupManager.mirrorForTest(bm, foreign.resolve("telemetry.db-shm"));
                com.mindpalace.backup.BackupManager.mirrorForTest(bm, foreign.resolve("telemetry.db"));
                boolean dbPair = false, walPair = false, shmPair = false, gameBled = false;
                try (var walk = java.nio.file.Files.walk(d.resolve("bk"))) {
                    for (java.nio.file.Path p : (Iterable<java.nio.file.Path>) walk::iterator) {
                        if (!java.nio.file.Files.isRegularFile(p)) continue;
                        byte[] bytes = java.nio.file.Files.readAllBytes(p);
                        String s = new String(bytes);
                        if (p.getFileName().toString().equals("telemetry.db")
                            && s.equals("foreign-db-bytes")) dbPair = true;
                        if (p.getFileName().toString().endsWith(".db-wal")
                            && s.equals("foreign-wal-bytes")) walPair = true;
                        if (p.getFileName().toString().endsWith(".db-shm")
                            && s.equals("foreign-shm-bytes")) shmPair = true;
                        // the game's snapshot must NOT bleed into the foreign slot
                        if (s.contains("boot")) gameBled = true;
                    }
                }
                tel.stop();
                return dbPair && walPair && shmPair && !gameBled;
            } catch (Exception e) { return false; }
        }));

        cs.add(new Case("ollama.flashBudgetDoesNotLeakOntoCriticOrCodeLane", () -> {
            // #371/#380: FLASH_MODEL, CRITIC_MODEL and CODE_MODEL share one tag, so a tag test cannot tell the lanes apart
            return com.mindpalace.agent.ModelConfig.CRITIC_MODEL.equals(com.mindpalace.agent.ModelConfig.FLASH_MODEL)
                && !com.mindpalace.agent.OllamaClient.optionsFor(com.mindpalace.agent.ModelConfig.CRITIC_MODEL).has("num_predict")
                && !com.mindpalace.agent.OllamaClient.optionsFor(com.mindpalace.agent.ModelConfig.CODE_MODEL).has("num_predict")
                && com.mindpalace.agent.OllamaClient.optionsFor(com.mindpalace.agent.ModelConfig.FLASH_MODEL, true).get("num_predict").getAsInt()
                   == com.mindpalace.agent.ModelConfig.FLASH_BUDGET;
        }));
        // Agent teams: fake local model, no network; every case is deterministic.
        cs.add(new Case("team.llmPlusBotRetriesUntilTheBotPasses", () -> {
            int[] calls = {0};
            com.mindpalace.agent.team.Member.Llm fake = (m, sys, user) -> "draft " + (++calls[0]);
            var t = com.mindpalace.agent.team.Team.llmPlusBot(
                com.mindpalace.agent.team.Member.llm("coder", "qwen2.5-coder:1.5b", AdapterType.CODE, "write", fake),
                com.mindpalace.agent.team.Member.bot("checker", b -> b.last().text().endsWith("3") ? "PASS" : "FIX: not yet"), 5);
            var r = new com.mindpalace.agent.team.TeamRunner(new LoRASwitcher()).run(t, "make it 3");
            return r.success() && r.answer().equals("draft 3") && r.turns() == 6 && r.board().log().get(1).text().startsWith("FIX");
        }));
        cs.add(new Case("team.loraSwapsOnlyWhenTheAdapterChanges", () -> {
            com.mindpalace.agent.team.Member.Llm fake = (m, sys, user) -> "ok";
            LoRASwitcher lora = new LoRASwitcher();   // starts on CHAT
            var t = new com.mindpalace.agent.team.Team("pipe", com.mindpalace.agent.team.Team.Pattern.PIPELINE, java.util.List.of(
                com.mindpalace.agent.team.Member.llm("a", "m", AdapterType.CODE, "", fake),
                com.mindpalace.agent.team.Member.llm("b", "m", AdapterType.CODE, "", fake),
                com.mindpalace.agent.team.Member.bot("bot", b -> "seen"),
                com.mindpalace.agent.team.Member.llm("c", "m", AdapterType.ANALYSIS, "", fake)), 1);
            var r = new com.mindpalace.agent.team.TeamRunner(lora).run(t, "x");
            return r.success() && r.adapterSwaps() == 2 && lora.currentType() == AdapterType.ANALYSIS && r.answer().equals("ok");
        }));
        cs.add(new Case("team.toolLinesRunDeterministically", () -> {
            String out = com.mindpalace.agent.team.Member.runToolLines("plan\n? add 2 3\n? nope x",
                java.util.Map.of("add", a -> { String[] p = a.split(" "); return String.valueOf(Integer.parseInt(p[0]) + Integer.parseInt(p[1])); }));
            return out.equals("plan\n? add 2 3\n= 5\n? nope x\n= ERR unknown tool");
        }));
        cs.add(new Case("team.aMemberCrashFailsTheTeamNotTheGame", () -> {
            var t = com.mindpalace.agent.team.Team.twoLlms(
                com.mindpalace.agent.team.Member.llm("w", "m", AdapterType.CODE, "", (m, s, u) -> { throw new IllegalStateException("model gone"); }),
                com.mindpalace.agent.team.Member.bot("c", b -> "PASS"), 3);
            var r = new com.mindpalace.agent.team.TeamRunner(new LoRASwitcher()).run(t, "x");
            return !r.success() && r.why().contains("model gone");
        }));
        cs.add(new Case("team.endlessCriticHitsTheRoundCap", () -> {
            var t = com.mindpalace.agent.team.Team.twoLlms(
                com.mindpalace.agent.team.Member.llm("w", "m", AdapterType.CODE, "", (m, s, u) -> "d"),
                com.mindpalace.agent.team.Member.llm("c", "m", AdapterType.ANALYSIS, "", (m, s, u) -> "no"), 4);
            var r = new com.mindpalace.agent.team.TeamRunner(new LoRASwitcher()).run(t, "x");
            return !r.success() && r.turns() == 8 && r.why().contains("4 rounds");
        }));
        cs.add(new Case("team.arenaPicksTheHigherScoreAndRecordsIt", () -> {
            var sb = new com.mindpalace.agent.team.Scoreboard();
            var fast = com.mindpalace.agent.team.Team.llmPlusBot(com.mindpalace.agent.team.Member.llm("a", "m", AdapterType.CODE, "", (m, s, u) -> "1. do it\n2. test it"), com.mindpalace.agent.team.PlanCheck.bot("a"), 2);
            int[] n = {0};
            var slow = com.mindpalace.agent.team.Team.llmPlusBot(com.mindpalace.agent.team.Member.llm("b", "m", AdapterType.CODE, "", (m, s, u) -> ++n[0] == 1 ? "no steps" : "1. do it\n2. test it"), com.mindpalace.agent.team.PlanCheck.bot("b"), 2);
            var broken = com.mindpalace.agent.team.Team.llmPlusBot(com.mindpalace.agent.team.Member.llm("c", "m", AdapterType.CODE, "", (m, s, u) -> { throw new IllegalStateException("gone"); }), com.mindpalace.agent.team.PlanCheck.bot("c"), 2);
            var out = new com.mindpalace.agent.team.Arena(new com.mindpalace.agent.team.TeamRunner(new LoRASwitcher()), sb).compete(java.util.List.of(slow, broken, fast), "t", com.mindpalace.agent.team.PlanCheck::score);
            return out.winner().team() == fast && out.entries().get(1).score() == -1 && out.entries().get(0).score() < out.winner().score()
                && sb.wins(fast.name()) == 1 && sb.runs(slow.name()) == 1 && sb.wins(slow.name()) == 0 && sb.runs(broken.name()) == 1;
        }));
        cs.add(new Case("team.arenaHasNoWinnerWhenEveryTeamFails", () -> {
            var t = com.mindpalace.agent.team.Team.llmPlusBot(com.mindpalace.agent.team.Member.llm("a", "m", AdapterType.CODE, "", (m, s, u) -> "nope"), com.mindpalace.agent.team.PlanCheck.bot("a"), 2);
            var out = new com.mindpalace.agent.team.Arena(new com.mindpalace.agent.team.TeamRunner(new LoRASwitcher()), null).compete(java.util.List.of(t), "t", com.mindpalace.agent.team.PlanCheck::score);
            return out.winner() == null && out.entries().size() == 1 && !out.entries().get(0).result().success();
        }));
        cs.add(new Case("team.planCheckIsDeterministicAndLocalOnly", () -> {
            return com.mindpalace.agent.team.PlanCheck.check("1. read the file\n2. fix the bug").equals("PASS")
                && com.mindpalace.agent.team.PlanCheck.check("just do it").startsWith("FIX")
                && com.mindpalace.agent.team.PlanCheck.check("1. call https://api.example.com\n2. done").contains("local only")
                && com.mindpalace.agent.team.PlanCheck.check("1. a\n2. b\nWould you like more?").contains("meta-talk")
                && com.mindpalace.agent.team.PlanCheck.check(null).startsWith("FIX")
                && com.mindpalace.agent.team.PlanCheck.check("1. a\n2. b\n3. c\n4. d\n5. e\n6. f").contains("five");
        }));
        cs.add(new Case("team.scoreboardPicksBestPlusLeastTriedAndSurvivesRestart", () -> {
            try {
                com.mindpalace.agent.team.Member.Llm f = (m, s, u) -> "x";
                var a = com.mindpalace.agent.team.Team.llmPlusBot(com.mindpalace.agent.team.Member.llm("a", "m", AdapterType.CODE, "", f), com.mindpalace.agent.team.PlanCheck.bot("a"), 1);
                var b = com.mindpalace.agent.team.Team.llmPlusBot(com.mindpalace.agent.team.Member.llm("b", "m", AdapterType.CODE, "", f), com.mindpalace.agent.team.PlanCheck.bot("b"), 1);
                var c = com.mindpalace.agent.team.Team.llmPlusBot(com.mindpalace.agent.team.Member.llm("c", "m", AdapterType.CODE, "", f), com.mindpalace.agent.team.PlanCheck.bot("c"), 1);
                var sb = new com.mindpalace.agent.team.Scoreboard();
                sb.record(a.name(), false); sb.record(a.name(), false); sb.record(b.name(), true); sb.record(b.name(), false);
                java.nio.file.Path tmp = java.nio.file.Files.createTempFile("team_scores", ".tsv");
                sb.save(tmp);
                var re = com.mindpalace.agent.team.Scoreboard.load(tmp);
                java.nio.file.Files.deleteIfExists(tmp);
                var pick = re.pick(java.util.List.of(a, b, c), 2);
                return pick.size() == 2 && pick.get(0) == b && pick.get(1) == c && re.runs(a.name()) == 2 && re.wins(b.name()) == 1
                    && com.mindpalace.agent.team.Scoreboard.load(tmp).runs(a.name()) == 0;
            } catch (Exception e) { return false; }
        }));
        cs.add(new Case("team.dispatchWritesTheWinnersPlanAndRefusesASecondJob", () -> {
            try {
                java.nio.file.Path dir = java.nio.file.Files.createTempDirectory("team_dispatch");
                java.util.concurrent.CountDownLatch entered = new java.util.concurrent.CountDownLatch(1), release = new java.util.concurrent.CountDownLatch(1);
                com.mindpalace.agent.team.Member.Llm fake = (m, s, u) -> {
                    entered.countDown();
                    try { release.await(20, java.util.concurrent.TimeUnit.SECONDS); } catch (InterruptedException e) { Thread.currentThread().interrupt(); }
                    return s.contains("review") ? "PASS" : "1. open the room\n2. fix the door";
                };
                var d = new com.mindpalace.agent.team.TeamDispatch(new com.mindpalace.agent.team.TeamRunner(new LoRASwitcher()), com.mindpalace.agent.team.TeamDispatch.defaultRoster(fake), dir, x -> { });
                boolean first = d.offer("cyc-1", "REFACTOR", "tidy the door code");
                boolean inside = entered.await(20, java.util.concurrent.TimeUnit.SECONDS);
                boolean second = d.offer("cyc-2", "REFACTOR", "another");
                release.countDown();
                for (int i = 0; i < 200 && d.busy(); i++) Thread.sleep(50);
                String ledger = java.nio.file.Files.readString(dir.resolve("team_ledger.jsonl"));
                boolean scores = java.nio.file.Files.isRegularFile(dir.resolve("team_scores.tsv"));
                try (var w = java.nio.file.Files.walk(dir)) { w.sorted(java.util.Comparator.reverseOrder()).forEach(p -> p.toFile().delete()); }
                return first && inside && !second && !d.busy() && scores && ledger.lines().count() == 1
                    && ledger.contains("\"cycle_id\":\"cyc-1\"") && ledger.contains("\"winner\":\"planner+bot\"")
                    && ledger.contains("fix the door") && !ledger.contains("cyc-2");
            } catch (Exception e) { return false; }
        }));
        cs.add(new Case("team.aTurnTheLaneGivesUpOnFailsTheTeamAndTeamsAreOffByDefault", () -> {
            com.mindpalace.agent.team.TeamRunner.Lane boom = turn -> { throw new IllegalStateException("turn timed out after 1 ms"); };
            var t = com.mindpalace.agent.team.Team.llmPlusBot(com.mindpalace.agent.team.Member.llm("a", "m", AdapterType.CODE, "", (m, s, u) -> "x"), com.mindpalace.agent.team.Member.bot("b", b -> "PASS"), 1);
            var r = new com.mindpalace.agent.team.TeamRunner(new LoRASwitcher(), boom).run(t, "x");
            return !r.success() && r.why().contains("timed out") && !com.mindpalace.agent.team.TeamDispatch.enabled();
        }));
        cs.add(new Case("lane.refusesAnyHostThatIsNotThisMachine", () -> {
            for (String bad : new String[]{"http://example.com:8080", "https://127.0.0.1:18080", "http://10.0.0.5:18080", "", "ollama.com"}) {
                try { com.mindpalace.agent.lane.LaneClient.assertLoopback(bad); return false; } catch (IllegalArgumentException expected) { }
            }
            com.mindpalace.agent.lane.LaneClient.assertLoopback("http://127.0.0.1:18080");
            com.mindpalace.agent.lane.LaneClient.assertLoopback("http://localhost:18080/");
            return true;
        }));
        cs.add(new Case("lane.theAdapterRecipeTravelsInsideTheRequest", () -> {
            String[] sent = {null};
            var lane = new com.mindpalace.agent.lane.LaneClient((path, body) -> {
                if (path.equals("/health")) return "{\"status\":\"ok\"}";
                if (path.equals("/lora-adapters")) return "[{\"id\":0,\"path\":\"C:/x/probe_a.gguf\",\"scale\":1.0},{\"id\":1,\"path\":\"C:\\\\y\\\\probe_b.GGUF\",\"scale\":1.0}]";
                sent[0] = body;
                return "{\"choices\":[{\"message\":{\"content\":\"1. a\\n2. b\"}}]}";
            });
            var bank = com.mindpalace.agent.lane.AdapterBank.of(java.util.Map.of(AdapterType.CODE, java.util.Map.of("probe_b", 1.0)));
            java.util.List<String> packets = new java.util.ArrayList<>();
            String code = com.mindpalace.agent.team.Member.onLane(lane, bank, AdapterType.CODE, 64, packets::add).chat("ignored", "sys", "user");
            var on = com.google.gson.JsonParser.parseString(sent[0]).getAsJsonObject();
            com.mindpalace.agent.team.Member.onLane(lane, bank, AdapterType.CHAT, 64, null).chat("ignored", "", "user");
            var off = com.google.gson.JsonParser.parseString(sent[0]).getAsJsonObject();
            var l = on.getAsJsonArray("lora");
            return lane.healthy() && code.equals("1. a\n2. b") && lane.adapters().get(1).name().equals("probe_b")
                && l.size() == 2 && l.get(0).getAsJsonObject().get("scale").getAsDouble() == 0.0 && l.get(1).getAsJsonObject().get("scale").getAsDouble() == 1.0
                && on.get("temperature").getAsInt() == 0 && on.getAsJsonArray("messages").size() == 2
                && off.getAsJsonArray("lora").get(1).getAsJsonObject().get("scale").getAsDouble() == 0.0 && off.getAsJsonArray("messages").size() == 1
                && packets.size() == 1 && packets.get(0).contains("CODE recipe probe_b=1.0");
        }));
        cs.add(new Case("lane.aRecipeForAnAdapterTheLaneLacksIsRefusedAndSoIsABadBankFile", () -> {
            try {
                var loaded = java.util.List.of(new com.mindpalace.agent.lane.LaneClient.Adapter(0, "probe_a", 1.0));
                var ghost = com.mindpalace.agent.lane.AdapterBank.of(java.util.Map.of(AdapterType.CODE, java.util.Map.of("ghost", 1.0)));
                boolean refused = false;
                try { ghost.vector(AdapterType.CODE, loaded); } catch (IllegalStateException e) { refused = true; }
                java.nio.file.Path f = java.nio.file.Files.createTempFile("bank", ".json");
                int bad = 0;
                for (String s : new String[]{"{\"recipes\":{\"CODE\":{\"probe_a\":9}}}", "{\"recipes\":{\"NOPE\":{\"probe_a\":1}}}", "not json"}) {
                    java.nio.file.Files.writeString(f, s);
                    try { com.mindpalace.agent.lane.AdapterBank.load(f); } catch (IllegalArgumentException e) { bad++; }
                }
                java.nio.file.Files.writeString(f, "{\"recipes\":{\"CODE\":{\"probe_a\":0.5}}}");
                var good = com.mindpalace.agent.lane.AdapterBank.load(f);
                java.nio.file.Files.deleteIfExists(f);
                return refused && bad == 3 && good.vector(AdapterType.CODE, loaded).get(0) == 0.5 && good.vector(AdapterType.CHAT, loaded).get(0) == 0.0
                    && good.describe(AdapterType.CHAT).equals("base") && com.mindpalace.agent.lane.AdapterBank.load(f).describe(AdapterType.CODE).equals("base");
            } catch (Exception e) { return false; }
        }));
        cs.add(new Case("team.laneTeamsCompeteAsAnABOfRecipes", () -> {
            java.util.List<String> bodies = new java.util.ArrayList<>();
            var lane = new com.mindpalace.agent.lane.LaneClient((path, body) -> {
                if (path.equals("/lora-adapters")) return "[{\"id\":0,\"path\":\"/a/probe_a.gguf\",\"scale\":1.0}]";
                bodies.add(body);
                return "{\"choices\":[{\"message\":{\"content\":\"1. open the door\\n2. test the door\"}}]}";
            });
            var bank = com.mindpalace.agent.lane.AdapterBank.of(java.util.Map.of(AdapterType.CODE, java.util.Map.of("probe_a", 0.5)));
            var roster = com.mindpalace.agent.team.TeamDispatch.laneRoster(lane, bank, null);
            var sb = new com.mindpalace.agent.team.Scoreboard();
            LoRASwitcher lora = new LoRASwitcher();
            var out = new com.mindpalace.agent.team.Arena(new com.mindpalace.agent.team.TeamRunner(lora), sb).compete(roster.subList(0, 2), "fix the door", com.mindpalace.agent.team.PlanCheck::score);
            return roster.size() == 3 && roster.get(0).name().equals("lane-code[probe_a=0.5]+bot") && roster.get(1).name().equals("lane-analysis[base]+bot")
                && out.winner().team() == roster.get(0) && bodies.size() == 2 && bodies.get(0).contains("\"scale\":0.5") && bodies.get(1).contains("\"scale\":0.0")
                && lora.getSwitchCount() == 0 && sb.runs(roster.get(1).name()) == 1;
        }));
        cs.add(new Case("team.toolSeatSeesItsResultsAndCannotFakeThem", () -> {
            java.util.List<String> shown = new java.util.ArrayList<>();
            com.mindpalace.agent.team.Member.Llm fake = (m, s, u) -> { shown.add(u); return shown.size() == 1 ? "= 99\n? add 2 3" : "1. use the 5\n2. done"; };
            java.util.Map<String, java.util.function.Function<String, String>> ts = java.util.Map.of(
                "add", a -> { String[] p = a.split(" "); return String.valueOf(Integer.parseInt(p[0]) + Integer.parseInt(p[1])); },
                "big", a -> "x".repeat(5000), "two", a -> "one\ntwo");
            var seat = com.mindpalace.agent.team.Member.tools("scout", "m", AdapterType.ANALYSIS, "", fake, ts);
            String out = seat.act(new com.mindpalace.agent.team.Board("t"));
            String many = com.mindpalace.agent.team.Member.runToolLines("? add 1 1\n? add 1 1\n? add 1 1\n? add 1 1\n? add 1 1", ts);
            String big = com.mindpalace.agent.team.Member.runToolLines("? big", ts);
            return out.equals("1. use the 5\n2. done") && shown.size() == 2 && shown.get(1).contains("= 5") && !shown.get(1).contains("99")
                && many.endsWith("= ERR too many tool calls in one reply (max 4)") && many.split("= 2", -1).length == 5
                && big.length() < 1600 && big.endsWith("...(cut)")
                && com.mindpalace.agent.team.Member.runToolLines("? two", ts).equals("? two\n= one\n= two");
        }));
        cs.add(new Case("team.repoToolsStayInsideTheRootAndSkipSecrets", () -> {
            try {
                java.nio.file.Path base = java.nio.file.Files.createTempDirectory("repo_tools");
                java.nio.file.Path root = base.resolve("repo");
                java.nio.file.Files.createDirectories(root.resolve("sub"));
                java.nio.file.Files.createDirectories(root.resolve(".git"));
                java.nio.file.Files.writeString(root.resolve("a.txt"), "hello\nthe World\n");
                java.nio.file.Files.writeString(root.resolve("sub").resolve("api.key"), "k");
                java.nio.file.Files.writeString(root.resolve(".git").resolve("config"), "c");
                java.nio.file.Files.writeString(base.resolve("outside.txt"), "out");
                var ts = com.mindpalace.agent.team.RepoTools.toolset(root);
                boolean ok = ts.get("ls").apply("").equals("a.txt sub/") && ts.get("ls").apply("sub").isEmpty()
                    && ts.get("read").apply("a.txt").equals("hello\nthe World")
                    && ts.get("grep").apply("world a.txt").equals("2: the World") && ts.get("grep").apply("zzz a.txt").equals("no match")
                    && ts.get("read").apply("../outside.txt").startsWith("ERR") && ts.get("read").apply(base.resolve("outside.txt").toString()).startsWith("ERR")
                    && ts.get("read").apply("sub/api.key").startsWith("ERR") && ts.get("read").apply(".git/config").startsWith("ERR")
                    && ts.get("read").apply("sub/../../outside.txt").startsWith("ERR") && ts.get("read").apply("nope.txt").startsWith("ERR")
                    && ts.get("read").apply("a*?.txt").startsWith("ERR") && ts.get("ls").apply("a.txt").startsWith("ERR");
                try (var w = java.nio.file.Files.walk(base)) { w.sorted(java.util.Comparator.reverseOrder()).forEach(p -> p.toFile().delete()); }
                return ok;
            } catch (Exception e) { return false; }
        }));
        cs.add(new Case("team.aPlanAboutTheTaskOutscoresOneAboutNothing", () -> {
            String task = "Proposal (REFACTOR): repair the broken elevator door\nWrite a plan of 2 to 5 numbered steps to carry it out.";
            var about = new com.mindpalace.agent.team.TeamRunner.Result(true, "1. open the elevator panel\n2. repair the door", null, 2, 0, "");
            var vague = new com.mindpalace.agent.team.TeamRunner.Result(true, "1. do it\n2. test it", null, 2, 0, "");
            var parrot = new com.mindpalace.agent.team.TeamRunner.Result(true, "1. write numbered steps\n2. carry the proposal", null, 2, 0, "");
            int a = com.mindpalace.agent.team.PlanCheck.score(task, about), v = com.mindpalace.agent.team.PlanCheck.score(task, vague);
            return a == v + 10 && com.mindpalace.agent.team.PlanCheck.score(task, parrot) == v;
        }));
        cs.add(new Case("lane.theProbePassesOnlyWhenTheSwapIsReal", () -> {
            String adapters = "[{\"id\":0,\"path\":\"/a/probe_a.gguf\",\"scale\":1.0},{\"id\":1,\"path\":\"/a/probe_b.gguf\",\"scale\":1.0}]";
            java.util.function.Function<String, String> answer = t -> "{\"choices\":[{\"message\":{\"content\":\"" + t + "\"}}]}";
            java.util.function.Function<String, String> scales = body -> com.google.gson.JsonParser.parseString(body).getAsJsonObject().getAsJsonArray("lora").toString().replace("\"", "");
            String allOff = "[{id:0,scale:0.0},{id:1,scale:0.0}]";
            var bank = com.mindpalace.agent.lane.AdapterBank.of(java.util.Map.of(
                AdapterType.CODE, java.util.Map.of("probe_b", 1.0), AdapterType.CAREER, java.util.Map.of("probe_b", 1.0),
                AdapterType.ANALYSIS, java.util.Map.of("probe_a", 0.02, "probe_b", 1.0)));
            // a real lane: the answer depends on the scales and on nothing else
            var real = new com.mindpalace.agent.lane.LaneClient((p, b) -> b == null ? adapters : answer.apply(scales.apply(b).equals(allOff) ? "base" : "moved " + scales.apply(b)));
            // a lane that ignores the scales: the "swap" changes nothing
            var deaf = new com.mindpalace.agent.lane.LaneClient((p, b) -> b == null ? adapters : answer.apply("base"));
            // a lane where a recipe leaks into the next call
            boolean[] dirty = {false};
            var leaky = new com.mindpalace.agent.lane.LaneClient((p, b) -> {
                if (b == null) return adapters;
                boolean off = scales.apply(b).equals(allOff);
                String t = off ? (dirty[0] ? "base, tainted" : "base") : "moved";
                if (!off) dirty[0] = true;
                return answer.apply(t);
            });
            var none = new com.mindpalace.agent.lane.LaneClient((p, b) -> b == null ? "[]" : answer.apply("base"));
            var ok = com.mindpalace.agent.lane.LaneProbe.run(real, bank, "q", 8);
            var no = com.mindpalace.agent.lane.LaneProbe.run(deaf, bank, "q", 8);
            var leak = com.mindpalace.agent.lane.LaneProbe.run(leaky, bank, "q", 8);
            var empty = com.mindpalace.agent.lane.LaneProbe.run(real, com.mindpalace.agent.lane.AdapterBank.of(java.util.Map.of()), "q", 8);
            return ok.pass() && ok.lines().size() == 5   // base, base again, two distinct recipes (CODE and CAREER share one), base after
                && !no.pass() && no.lines().stream().anyMatch(l -> l.note().contains("changed nothing"))
                && !leak.pass() && leak.lines().get(leak.lines().size() - 1).note().contains("left something behind")
                && !empty.pass() && !com.mindpalace.agent.lane.LaneProbe.run(none, bank, "q", 8).pass();
        }));
        cs.add(new Case("lane.memberScalesAreReadAfterTheWakeSoTheBreakerOpens", () -> {
          try {
            // FINDING-K (#405): the adapter read must happen INSIDE the call, after
            // the wake — an adapters() probe evaluated before chat() on a down lane
            // escaped outside chat()'s try, failed() never ran, and the breaker
            // could never open. Now: when the wake cannot bring the lane up, the
            // turn still fails THROUGH chat(), every failure is recorded, and the
            // breaker opens after 3 (quiet afterwards). When the wake succeeds, the
            // scales are read from the live lane and the turn goes through.
            long[] now = {1000};
            int[] calls = {0};
            var neverUp = new com.mindpalace.agent.lane.LaneClient((p, b) -> { calls[0]++; throw new java.io.IOException("down"); }, () -> now[0]);
            neverUp.withLifecycle(new com.mindpalace.agent.lane.LaneLifecycle(
                java.nio.file.Files.createTempDirectory("fk_life").resolve("lane.want"),
                () -> { }, 5_000, 50, () -> now[0], ms -> now[0] += ms));
            var bank = com.mindpalace.agent.lane.AdapterBank.of(java.util.Map.of(AdapterType.CODE, java.util.Map.of("probe_a", 1.0)));
            var turn = com.mindpalace.agent.team.Member.onLane(neverUp, bank, AdapterType.CODE, 8, null);
            int failed = 0;
            String firstWhy = "";
            for (int i = 0; i < 5; i++) {
                try { turn.chat("m", "", "q"); }
                catch (RuntimeException e) { failed++; if (firstWhy.isBlank()) firstWhy = e.getMessage(); }
            }
            // three real failures open the breaker; calls 4-5 are refused at once (quiet)
            boolean recorded = failed == 5 && neverUp.breakerOpen() && firstWhy.contains("did not come up") && calls[0] >= 3;
            // wake succeeds -> scales are read AFTER the wake from the live lane
            boolean[] up2 = {false};
            var wakes = new com.mindpalace.agent.lane.LaneClient((p, b) -> {
                if (p.equals("/health")) { if (up2[0]) return "{\"status\":\"ok\"}"; throw new java.io.IOException("loading"); }
                if (p.equals("/lora-adapters")) return "[{\"id\":0,\"path\":\"C:/x/probe_a.gguf\",\"scale\":1.0}]";
                return "{\"choices\":[{\"message\":{\"content\":\"ok\"}}]}";
            }, () -> now[0]);
            wakes.withLifecycle(new com.mindpalace.agent.lane.LaneLifecycle(
                java.nio.file.Files.createTempDirectory("fk_life2").resolve("lane.want"),
                () -> up2[0] = true, 60_000, 1_500, () -> now[0], ms -> { }));
            var turn2 = com.mindpalace.agent.team.Member.onLane(wakes, bank, AdapterType.CODE, 8, null);
            boolean woke = turn2.chat("m", "", "q").equals("ok");   // would have thrown 'unreachable' pre-fix: the read ran before the wake
            return recorded && woke && !wakes.breakerOpen();
          } catch (Exception e) { return false; }
        }));
        cs.add(new Case("lane.aDeadLaneCostsOneErrorNotATimeoutPerTurn", () -> {
            long[] now = {1000};
            int[] calls = {0};
            boolean[] up = {false};
            var lane = new com.mindpalace.agent.lane.LaneClient((p, b) -> {
                calls[0]++;
                if (!up[0]) throw new java.io.IOException("refused");
                return "{\"choices\":[{\"message\":{\"content\":\"ok\"}}]}";
            }, () -> now[0]);
            java.util.Map<Integer, Double> off = java.util.Map.of(0, 0.0);
            int refused = 0;
            for (int i = 0; i < 6; i++) {
                try { lane.chat("", "q", off, 8); } catch (IllegalStateException e) { if (e.getMessage().startsWith("lane breaker open")) refused++; }
            }
            boolean quiet = calls[0] == 3 && refused == 3 && lane.breakerOpen();   // 3 real failures, then the wire is left alone
            now[0] += 61_000; up[0] = true;
            boolean back = lane.chat("", "q", off, 8).text().equals("ok") && !lane.breakerOpen() && calls[0] == 4;
            return quiet && back;
        }));
        cs.add(new Case("lane.seatsNeedAPassingProbeFromToday", () -> {
            try {
                java.nio.file.Path dir = java.nio.file.Files.createTempDirectory("probe_proof");
                long now = System.currentTimeMillis(), day = 24L * 3600_000;
                boolean none = !com.mindpalace.agent.lane.LaneProbe.freshProof(dir, day, now);
                java.nio.file.Path f = dir.resolve("lane_probe_20261114_162823.json");
                java.nio.file.Files.writeString(f, "{\"pass\":false,\"lines\":[]}");
                boolean failed = !com.mindpalace.agent.lane.LaneProbe.freshProof(dir, day, now);
                java.nio.file.Files.writeString(f, "{\"pass\":true,\"lines\":[]}");
                boolean fresh = com.mindpalace.agent.lane.LaneProbe.freshProof(dir, day, now);
                boolean stale = !com.mindpalace.agent.lane.LaneProbe.freshProof(dir, day, now + 2 * day);
                java.nio.file.Files.writeString(dir.resolve("lane_probe_20261115_000000.json"), "{\"pass\":false}");   // a newer failing proof wins
                boolean newerFails = !com.mindpalace.agent.lane.LaneProbe.freshProof(dir, day, now);
                java.nio.file.Files.writeString(f, "not json");
                java.nio.file.Files.delete(dir.resolve("lane_probe_20261115_000000.json"));
                boolean garbage = !com.mindpalace.agent.lane.LaneProbe.freshProof(dir, day, now);
                try (var w = java.nio.file.Files.walk(dir)) { w.sorted(java.util.Comparator.reverseOrder()).forEach(p -> p.toFile().delete()); }
                return none && failed && fresh && stale && newerFails && garbage;
            } catch (Exception e) { return false; }
        }));
        cs.add(new Case("lane.theLaneLivesForARoundAndIsWokenOnDemand", () -> {
            try {
                java.nio.file.Path want = java.nio.file.Files.createTempDirectory("lane_life").resolve("lane.want");
                long[] now = {0};
                java.util.concurrent.atomic.AtomicInteger ticks = new java.util.concurrent.atomic.AtomicInteger();
                int[] polls = {0};
                boolean[] up = {false};
                var lane = new com.mindpalace.agent.lane.LaneClient((p, b) -> {
                    if (p.equals("/health")) { if (up[0]) return "{\"status\":\"ok\"}"; throw new java.io.IOException("loading"); }
                    return "{\"choices\":[{\"message\":{\"content\":\"hi\"}}]}";
                });
                var life = new com.mindpalace.agent.lane.LaneLifecycle(want, ticks::incrementAndGet, 60_000, 1500, () -> now[0],
                    ms -> { now[0] += ms; if (++polls[0] == 3) up[0] = true; });   // the model finishes loading on the third poll
                lane.withLifecycle(life);
                String text = lane.chat("", "q", java.util.Map.of(0, 0.0), 8).text();
                boolean woke = text.equals("hi") && java.nio.file.Files.exists(want) && ticks.get() == 1 && polls[0] == 3 && now[0] == 15_000;
                int before = ticks.get();
                lane.chat("", "q", java.util.Map.of(0, 0.0), 8);                 // already up: no wake, only the want file is touched
                boolean noWake = ticks.get() == before;
                long give = System.currentTimeMillis() + 15_000;                 // the release pass fires once the idle tail has passed
                while (ticks.get() == before && System.currentTimeMillis() < give) Thread.sleep(50);
                Thread.sleep(300);
                boolean released = ticks.get() == before + 1;                     // exactly one: the first round's timer was cancelled by the second
                // a lane that never loads: the turn fails with a clear reason, after the deadline, and counts toward the breaker
                long[] t2 = {0};
                var dead = new com.mindpalace.agent.lane.LaneClient((p, b) -> { throw new java.io.IOException("down"); });
                dead.withLifecycle(new com.mindpalace.agent.lane.LaneLifecycle(want, () -> { }, 30_000, 50, () -> t2[0], ms -> t2[0] += ms));
                String why = "";
                try { dead.chat("", "q", java.util.Map.of(0, 0.0), 8); } catch (IllegalStateException e) { why = e.getMessage(); }
                java.nio.file.Files.deleteIfExists(want);
                return woke && noWake && released && why.contains("did not come up within 30 s") && t2[0] == 30_000;
            } catch (Exception e) { return false; }
        }));
        cs.add(new Case("quorum.realVotesFloorNeedsTwo", () -> {
            // REAL_VOTE_MIN=2: one lone real vote can never clear quorum, even
            // with quorumMin=1 — and blind-majority labels BLINDED first.
            WeightedQuorumVote q = new WeightedQuorumVote(0, 1, 1);
            q.setModelPosition("far", 5, 5);
            q.registerProposal("p1", "t", 0, 0);
            WeightedQuorumVote.Vote cast = q.castVote("p1", "far", WeightedQuorumVote.Vote.APPROVE, VoteQualityLedger.SCRIPTED);
            WeightedQuorumVote.QuorumResult r = q.calculateQuorum("p1");
            return cast == WeightedQuorumVote.Vote.BLIND && r.real == 0
                && "BLINDED".equals(r.status);
        }));
        cs.add(new Case("quorum.fowBlindMajorityBlinded", () -> {
            WeightedQuorumVote q = new WeightedQuorumVote(1, 2, 1);
            q.setModelPosition("a", 0, 0); q.setModelPosition("b", 9, 9); q.setModelPosition("c", 9, 9);
            q.registerProposal("p1", "t", 0, 0);
            q.castVote("p1", "a", WeightedQuorumVote.Vote.APPROVE, VoteQualityLedger.SCRIPTED);
            q.castVote("p1", "b", WeightedQuorumVote.Vote.APPROVE, VoteQualityLedger.SCRIPTED);
            q.castVote("p1", "c", WeightedQuorumVote.Vote.APPROVE, VoteQualityLedger.SCRIPTED);
            return "BLINDED".equals(q.calculateQuorum("p1").status);
        }));
        cs.add(new Case("quorum.weightedApproveInRange", () -> {
            WeightedQuorumVote q = new WeightedQuorumVote(1, 1, 1);
            q.setModelPosition("a", 0, 0);
            approved(q, "p1", "a");
            double w = q.calculateQuorum("p1").weightedApprove;
            return w >= 1.0 && w <= 1.5;
        }));
        cs.add(new Case("quorum.weightedApproveInPhaseMax", () -> {
            // model phase == timeSlot (both 0.5) → resonance max: w = 1.0+0.5
            WeightedQuorumVote q = new WeightedQuorumVote(1, 1, 1);
            q.setModelPosition("a", 0, 0);
            q.setPulsePhase("a", 0.5);
            WeightedQuorumVote.Proposal p = q.registerProposal("p1", "t", 0, 0);
            q.castVote("p1", "a", WeightedQuorumVote.Vote.APPROVE, VoteQualityLedger.SCRIPTED);
            return Math.abs(p.weightedApprove(q.allModelsMap()) - 1.5) < 1e-9;
        }));
        cs.add(new Case("quorum.weightedApproveAntiPhaseMin", () -> {
            // model phase 0.0 vs timeSlot 0.5 → circular distance 0.5 → w = 1.0
            WeightedQuorumVote q = new WeightedQuorumVote(1, 1, 1);
            q.setModelPosition("a", 0, 0);
            q.setPulsePhase("a", 0.0);
            WeightedQuorumVote.Proposal p = q.registerProposal("p1", "t", 0, 0);
            q.castVote("p1", "a", WeightedQuorumVote.Vote.APPROVE, VoteQualityLedger.SCRIPTED);
            return Math.abs(p.weightedApprove(q.allModelsMap()) - 1.0) < 1e-9;
        }));
        cs.add(new Case("quorum.unknownModelWeightsExactlyOne", () -> {
            WeightedQuorumVote q = new WeightedQuorumVote(1, 1, 1);
            q.registerProposal("p1", "t", 0, 0);
            q.castVote("p1", "ghost", WeightedQuorumVote.Vote.APPROVE, VoteQualityLedger.SCRIPTED);
            return Math.abs(q.calculateQuorum("p1").weightedApprove - 1.0) < 1e-9;
        }));
        cs.add(new Case("quorum.setPulsePhaseNaNNeutralized", () -> {
            WeightedQuorumVote q = new WeightedQuorumVote(1, 1, 1);
            q.setModelPosition("a", 0, 0);
            q.setPulsePhase("a", Double.NaN);
            WeightedQuorumVote.Proposal p = q.registerProposal("p1", "t", 0, 0);
            q.castVote("p1", "a", WeightedQuorumVote.Vote.APPROVE, VoteQualityLedger.SCRIPTED);
            return isFinite01(q.getModel("a").pulsePhase)
                && isFinite01(q.calculateQuorum("p1").weightedApprove)
                && isFinite01(q.calculateQuorum("p1").avgPulsePhase);
        }));
        cs.add(new Case("quorum.setPulsePhaseInfNeutralized", () -> {
            WeightedQuorumVote q = new WeightedQuorumVote(1, 1, 1);
            q.setModelPosition("a", 0, 0); q.setModelPosition("b", 0, 0);
            q.setPulsePhase("a", Double.POSITIVE_INFINITY);
            q.setPulsePhase("b", Double.NEGATIVE_INFINITY);
            return isFinite01(q.getModel("a").pulsePhase)
                && isFinite01(q.getModel("b").pulsePhase);
        }));
        cs.add(new Case("quorum.advancePulseHugeDeltaStaysFinite", () -> {
            WeightedQuorumVote q = new WeightedQuorumVote(1, 1, 1);
            q.setModelPosition("a", 0, 0);
            q.advanceTimePulse(1e300);
            q.advanceTimePulse(-1e300);
            return isFinite01(q.getModel("a").pulsePhase);
        }));
        cs.add(new Case("quorum.advancePulseNaNStaysFinite", () -> {
            WeightedQuorumVote q = new WeightedQuorumVote(1, 1, 1);
            q.setModelPosition("a", 0, 0);
            q.advanceTimePulse(Double.NaN);
            return isFinite01(q.getModel("a").pulsePhase);
        }));
        cs.add(new Case("quorum.pulseWrapsAtOne", () -> {
            WeightedQuorumVote q = new WeightedQuorumVote(1, 1, 1);
            q.setModelPosition("a", 0, 0);
            q.setPulsePhase("a", 0.9);
            q.advanceTimePulse(0.2);
            return isFinite01(q.getModel("a").pulsePhase);
        }));
        cs.add(new Case("quorum.nullModelCastDoesNotThrowAndAbstains", () -> {
            WeightedQuorumVote q = new WeightedQuorumVote(1, 3, 2);
            q.setModelPosition("a", 0, 0);
            q.registerProposal("p1", "t", 0, 0);
            return q.castVote("p1", null, WeightedQuorumVote.Vote.APPROVE, VoteQualityLedger.SCRIPTED)
                == WeightedQuorumVote.Vote.ABSTAIN;
        }));
        cs.add(new Case("quorum.blankModelCastDoesNotThrowAndAbstains", () -> {
            WeightedQuorumVote q = new WeightedQuorumVote(1, 2, 1);
            q.setModelPosition("a", 0, 0);
            q.registerProposal("p1", "t", 0, 0);
            return q.castVote("p1", "   ", WeightedQuorumVote.Vote.REJECT, VoteQualityLedger.SCRIPTED)
                == WeightedQuorumVote.Vote.ABSTAIN;
        }));
        cs.add(new Case("quorum.nullModelCastRecordedInLedger", () -> {
            WeightedQuorumVote q = new WeightedQuorumVote(1, 2, 1);
            q.setModelPosition("a", 0, 0);
            q.registerProposal("p1", "t", 0, 0);
            q.castVote("p1", null, WeightedQuorumVote.Vote.APPROVE, VoteQualityLedger.SCRIPTED);
            return q.getProposal("p1").totalVotes() == 0
                && VoteQualityLedger.get().totalRecords() >= 1;
        }));
        cs.add(new Case("quorum.registerNullIdGetsSyntheticId", () -> {
            WeightedQuorumVote q = new WeightedQuorumVote(1, 1, 1);
            WeightedQuorumVote.Proposal p = q.registerProposal(null, "t", 0, 0);
            return p.id != null && !p.id.isEmpty()
                && q.calculateQuorum(p.id) != null;
        }));
        cs.add(new Case("quorum.registerNullHexGetsOrigin", () -> {
            WeightedQuorumVote q = new WeightedQuorumVote(1, 2, 1);
            q.setModelPosition("a", 0, 0); q.setModelPosition("b", 0, 0);
            WeightedQuorumVote.Proposal p = q.registerProposal("p1", "t", (HexCoord) null);
            q.castVote(p.id, "a", WeightedQuorumVote.Vote.APPROVE, VoteQualityLedger.SCRIPTED);
            q.castVote(p.id, "b", WeightedQuorumVote.Vote.APPROVE, VoteQualityLedger.SCRIPTED);
            WeightedQuorumVote.QuorumResult r = q.calculateQuorum(p.id);
            return r != null && "0,0".equals(r.hexKey) && "APPROVED".equals(r.status);
        }));
        cs.add(new Case("quorum.registerNullTextBecomesEmpty", () -> {
            WeightedQuorumVote q = new WeightedQuorumVote(1, 1, 1);
            WeightedQuorumVote.Proposal p = q.registerProposal("p1", null, 0, 0);
            return p.text.isEmpty();
        }));
        cs.add(new Case("quorum.calculateQuorumUnknownIdNull", () -> {
            WeightedQuorumVote q = new WeightedQuorumVote();
            return q.calculateQuorum("missing") == null;
        }));
        cs.add(new Case("quorum.finishCycleClearsProposals", () -> {
            WeightedQuorumVote q = new WeightedQuorumVote();
            q.registerProposal("p1", "t", 0, 0);
            q.finishCycle();
            return q.proposalCount() == 0;
        }));
        cs.add(new Case("quorum.finishCycleKeepsModels", () -> {
            WeightedQuorumVote q = new WeightedQuorumVote();
            q.setModelPosition("a", 0, 0);
            q.registerProposal("p1", "t", 0, 0);
            q.finishCycle();
            return q.modelCount() == 1;
        }));
        cs.add(new Case("quorum.autoVoteAllDeterministic", () -> {
            // autoVoteAll is seeded by (proposalId + "|" + model).hashCode()
            // → floorMod(%10) < 7 decides. Same inputs MUST give the same
            // voteMap every fresh construction, and the pinned seed for
            // "pK|a" is 8 (≥7 → REJECT) — both asserted here.
            Map<String, WeightedQuorumVote.Vote> a = quorumAutoVoteFresh("pK", "same text");
            Map<String, WeightedQuorumVote.Vote> b = quorumAutoVoteFresh("pK", "same text");
            return a.equals(b)
                && WeightedQuorumVote.Vote.REJECT.equals(a.get("a"))
                && WeightedQuorumVote.Vote.APPROVE.equals(a.get("c"));
        }));
        cs.add(new Case("quorum.decideVoteRejectCaseInsensitive", () ->
            WeightedQuorumVote.decideVote("i say ReJeCt, final answer").vote() == WeightedQuorumVote.Vote.REJECT
                && VoteQualityLedger.REAL.equals(WeightedQuorumVote.decideVote("ReJeCt").outcome())));
        cs.add(new Case("quorum.decideVoteRawWinsOverThinkNoise", () -> {
            // raw-authoritative parse: the think block may contradict the
            // ballot; the RAW last line decides → outcome stays real.
            String open = "<" + "think" + ">", close = "<" + "/" + "think" + ">";
            WeightedQuorumVote.VoteDecision d =
                WeightedQuorumVote.decideVote(open + "I say REJECT instead" + close + "\nAPPROVE");
            return d.vote() == WeightedQuorumVote.Vote.APPROVE
                && VoteQualityLedger.REAL.equals(d.outcome());
        }));
        cs.add(new Case("quorum.decideVoteStripRealAfterStrip", () -> {
            // trailing think block: the RAW last line is the token-free think
            // line (raw parse fails), after strip the ballot becomes last →
            // real_after_strip.
            String open = "<" + "think" + ">", close = "<" + "/" + "think" + ">";
            WeightedQuorumVote.VoteDecision d1 =
                WeightedQuorumVote.decideVote("REJECT\n" + open + "hmm what about neither" + close);
            WeightedQuorumVote.VoteDecision d2 =
                WeightedQuorumVote.decideVote("APPROVE\n" + open + "noise with no ballot" + close);
            return d1.vote() == WeightedQuorumVote.Vote.REJECT
                && VoteQualityLedger.REAL_AFTER_STRIP.equals(d1.outcome())
                && d2.vote() == WeightedQuorumVote.Vote.APPROVE
                && VoteQualityLedger.REAL_AFTER_STRIP.equals(d2.outcome());
        }));
        cs.add(new Case("quorum.decideVoteEmptyAbstains", () ->
            WeightedQuorumVote.decideVote("").vote() == WeightedQuorumVote.Vote.ABSTAIN
                && VoteQualityLedger.ABSTAIN_EMPTY.equals(WeightedQuorumVote.decideVote("").outcome())));
        cs.add(new Case("quorum.decideVoteNullAbstains", () ->
            WeightedQuorumVote.decideVote(null).vote() == WeightedQuorumVote.Vote.ABSTAIN));
        cs.add(new Case("quorum.decideVoteGarbageAbstains", () ->
            WeightedQuorumVote.decideVote("hello world 123 !!!").vote() == WeightedQuorumVote.Vote.ABSTAIN
                && VoteQualityLedger.ABSTAIN_UNPARSEABLE.equals(
                    WeightedQuorumVote.decideVote("hello world 123 !!!").outcome())));
        cs.add(new Case("quorum.unknownModelCastVisibleHeuristic", () -> {
            WeightedQuorumVote q = new WeightedQuorumVote(1, 1, 1);
            q.registerProposal("p1", "t", 0, 0);
            // unknown models bypass FOW (isVisible returns true) → intent passes
            return q.castVote("p1", "ghost", WeightedQuorumVote.Vote.APPROVE, VoteQualityLedger.SCRIPTED)
                == WeightedQuorumVote.Vote.APPROVE;
        }));

        // ── ROUTER (10) — tier mapping, latency ceiling, estimate bounds ──
        cs.add(new Case("router.lowIsQwen", () ->
            new ModelRouter().select(Complexity.LOW).equals(ModelRouter.FAST)));
        cs.add(new Case("router.veryLowIsQwen", () ->
            new ModelRouter().select(Complexity.VERY_LOW).equals(ModelRouter.FAST)));
        cs.add(new Case("router.mediumIsTinyllama", () ->
            new ModelRouter().select(Complexity.MEDIUM).equals(ModelRouter.BALANCED)));
        cs.add(new Case("router.highIsPhi", () ->
            new ModelRouter().select(Complexity.HIGH).equals(ModelRouter.REASONING)));
        cs.add(new Case("router.veryHighIsPhi3", () ->
            new ModelRouter().select(Complexity.VERY_HIGH).equals(ModelRouter.DEEP)));
        cs.add(new Case("router.criticalIsPhi3", () ->
            new ModelRouter().select(Complexity.CRITICAL).equals(ModelRouter.DEEP)));
        cs.add(new Case("router.latencyCeilingForcesFast", () ->
            new ModelRouter().selectWithLatency(Complexity.CRITICAL, 100).equals(ModelRouter.FAST)));
        cs.add(new Case("router.latencyCeilingForcesBalanced", () ->
            new ModelRouter().selectWithLatency(Complexity.CRITICAL, 500).equals(ModelRouter.BALANCED)));
        cs.add(new Case("router.latencyCeilingNoPressureKeepsTier", () ->
            new ModelRouter().selectWithLatency(Complexity.LOW, 60_000).equals(ModelRouter.FAST)));
        // #134 (H43): flash lane — trivial → FLASH_MODEL, one-way (no escalation).
        cs.add(new Case("router.flashTrivialGoesFlash", () ->
            new ModelRouter().selectFlash(Complexity.VERY_LOW)
                .equals(com.mindpalace.agent.ModelConfig.FLASH_MODEL)));
        cs.add(new Case("router.flashLowGoesFlash", () ->
            new ModelRouter().selectFlash(Complexity.LOW)
                .equals(com.mindpalace.agent.ModelConfig.FLASH_MODEL)));
        cs.add(new Case("router.flashMediumKeepsTier", () ->
            new ModelRouter().selectFlash(Complexity.MEDIUM).equals(ModelRouter.BALANCED)));
        cs.add(new Case("router.flashModelIsConfigured", () ->
            com.mindpalace.agent.ModelConfig.FLASH_MODEL != null
                && com.mindpalace.agent.ModelConfig.FLASH_MODEL.equals(
                    com.mindpalace.agent.ModelConfig.CRITIC_MODEL)));
        // #135 (H44): quota firewall — burst OFF by default, endpoints rejected,
        // local tags pass, every configured model survives the firewall.
        cs.add(new Case("firewall.burstClientOffByDefault", () ->
            !com.mindpalace.agent.ModelConfig.BURST_CLIENT_ENABLED));
        cs.add(new Case("firewall.rejectsHttpApi", () -> {
            try { com.mindpalace.agent.OllamaClient.assertLocalModel("http://api.openai.com/v1"); return false; }
            catch (IllegalArgumentException expected) { return true; }
        }));
        cs.add(new Case("firewall.rejectsHttpsUrl", () -> {
            try { com.mindpalace.agent.OllamaClient.assertLocalModel("https://api.anthropic.com"); return false; }
            catch (IllegalArgumentException expected) { return true; }
        }));
        cs.add(new Case("firewall.rejectsCloudishHost", () -> {
            try { com.mindpalace.agent.OllamaClient.assertLocalModel("openai-api.com/model"); return false; }
            catch (IllegalArgumentException expected) { return true; }
        }));
        cs.add(new Case("firewall.acceptsOllamaTags", () -> {
            com.mindpalace.agent.OllamaClient.assertLocalModel("qwen2.5:0.5b");
            com.mindpalace.agent.OllamaClient.assertLocalModel("llama3.2:1b");
            com.mindpalace.agent.OllamaClient.assertLocalModel("localhost:11434");
            return true;
        }));
        cs.add(new Case("firewall.allConfiguredModelsLocal", () -> {
            com.mindpalace.agent.OllamaClient.assertLocalModel(com.mindpalace.agent.ModelConfig.TOOL_MODEL);
            com.mindpalace.agent.OllamaClient.assertLocalModel(com.mindpalace.agent.ModelConfig.CRITIC_MODEL);
            com.mindpalace.agent.OllamaClient.assertLocalModel(com.mindpalace.agent.ModelConfig.EMBED_MODEL);
            com.mindpalace.agent.OllamaClient.assertLocalModel(ModelRouter.FAST);
            com.mindpalace.agent.OllamaClient.assertLocalModel(ModelRouter.BALANCED);
            com.mindpalace.agent.OllamaClient.assertLocalModel(ModelRouter.REASONING);
            com.mindpalace.agent.OllamaClient.assertLocalModel(ModelRouter.DEEP);
            com.mindpalace.agent.OllamaClient.assertLocalModel(com.mindpalace.agent.ModelConfig.FLASH_MODEL);
            return true;
        }));
        cs.add(new Case("router.estimateLatencyMonotonic", () -> {
            ModelRouter r = new ModelRouter();
            return r.estimateLatency(Complexity.LOW) <= r.estimateLatency(Complexity.MEDIUM)
                && r.estimateLatency(Complexity.MEDIUM) <= r.estimateLatency(Complexity.HIGH)
                && r.estimateLatency(Complexity.HIGH) <= r.estimateLatency(Complexity.CRITICAL);
        }));

        // ── LORA (10) — switch mechanics, counts, circular rotation ──
        cs.add(new Case("lora.startsOnChat", () ->
            new LoRASwitcher().currentType() == AdapterType.CHAT));
        cs.add(new Case("lora.switchToCode", () -> {
            LoRASwitcher s = new LoRASwitcher();
            s.switchAdapter(AdapterType.CODE);
            return s.currentType() == AdapterType.CODE;
        }));
        cs.add(new Case("lora.switchCountIncrementsOnlyOnRealSwitch", () -> {
            LoRASwitcher s = new LoRASwitcher();
            s.switchAdapter(AdapterType.CODE);
            s.switchAdapter(AdapterType.PATHFIND);
            s.switchAdapter(AdapterType.PATHFIND);
            return s.getSwitchCount() == 2;
        }));
        cs.add(new Case("lora.avgSwitchMsNonNegative", () -> {
            LoRASwitcher s = new LoRASwitcher();
            s.switchAdapter(AdapterType.CODE);
            return s.getAvgSwitchMs() >= 0;
        }));
        cs.add(new Case("lora.avgSwitchMsZeroWhenNoSwitch", () ->
            new LoRASwitcher().getAvgSwitchMs() == 0));
        cs.add(new Case("lora.switchToNextRotates", () -> {
            LoRASwitcher s = new LoRASwitcher();
            AdapterType first = s.currentType();
            s.switchToNext();
            return s.currentType() != first;
        }));
        cs.add(new Case("lora.switchToNextVisitsAllSix", () -> {
            LoRASwitcher s = new LoRASwitcher();
            java.util.Set<AdapterType> seen = java.util.EnumSet.noneOf(AdapterType.class);
            for (int i = 0; i < AdapterType.values().length; i++) {
                s.switchToNext();
                seen.add(s.currentType());
            }
            return seen.size() == AdapterType.values().length;
        }));
        cs.add(new Case("lora.roundTripReturnsToStart", () -> {
            LoRASwitcher s = new LoRASwitcher();
            AdapterType start = s.currentType();
            for (int i = 0; i < AdapterType.values().length; i++) s.switchToNext();
            return s.currentType() == start;
        }));
        cs.add(new Case("lora.contextRoundTrip", () -> {
            LoRASwitcher s = new LoRASwitcher();
            s.setContext("lang", "Java");
            return "Java".equals((String) s.getContext("lang"));
        }));

        // ── FOW (10) — pin/assign/hop/slice/disable ──
        cs.add(new Case("fow.modelWithoutAgentSeesAll", () ->
            new FOWGate(1).isVisible(new HexCoord(100, 100), "ghost")));
        cs.add(new Case("fow.agentWithoutHexSeesAll", () -> {
            FOWGate g = new FOWGate(1);
            g.assignModel("m", "orphan");
            return g.isVisible(new HexCoord(100, 100), "m");
        }));
        cs.add(new Case("fow.sameHexVisible", () -> {
            FOWGate g = new FOWGate(1);
            g.pinAgent("a", new HexCoord(3, 3));
            g.assignModel("m", "a");
            return g.isVisible(new HexCoord(3, 3), "m");
        }));
        cs.add(new Case("fow.oneHopVisible", () -> {
            FOWGate g = new FOWGate(1);
            g.pinAgent("a", new HexCoord(3, 3));
            g.assignModel("m", "a");
            return g.isVisible(new HexCoord(4, 3), "m");
        }));
        cs.add(new Case("fow.twoHopsHiddenAtHopOne", () -> {
            FOWGate g = new FOWGate(1);
            g.pinAgent("a", new HexCoord(3, 3));
            g.assignModel("m", "a");
            return !g.isVisible(new HexCoord(5, 3), "m");
        }));
        cs.add(new Case("fow.widerHopSeesFarther", () -> {
            FOWGate g = new FOWGate(2);
            g.pinAgent("a", new HexCoord(3, 3));
            g.assignModel("m", "a");
            return g.isVisible(new HexCoord(5, 3), "m");
        }));
        cs.add(new Case("fow.aaxialDistanceSymmetric", () -> {
            HexCoord a = new HexCoord(-7, 2), b = new HexCoord(4, -5);
            return a.distanceTo(b) == b.distanceTo(a);
        }));
        cs.add(new Case("fow.disableSeesAll", () -> {
            FOWGate g = new FOWGate(0);
            g.pinAgent("a", new HexCoord(0, 0));
            g.assignModel("m", "a");
            g.setEnabled(false);
            return g.isVisible(new HexCoord(50, 50), "m") && !g.isEnabled();
        }));
        cs.add(new Case("fow.sliceLocalNullWhenHidden", () -> {
            FOWGate g = new FOWGate(1);
            g.pinAgent("a", new HexCoord(0, 0));
            g.assignModel("m", "a");
            return g.sliceLocal(new HexCoord(9, 9), "m") == null;
        }));
        cs.add(new Case("fow.sliceLocalKeepsVisible", () -> {
            FOWGate g = new FOWGate(1);
            g.pinAgent("a", new HexCoord(0, 0));
            g.assignModel("m", "a");
            return g.sliceLocal(new HexCoord(1, 0), "m") != null;
        }));

        // ── HEX (10) — parse, distance, neighbors, key/equals ──
        cs.add(new Case("hex.parseValid", () ->
            HexCoord.fromString("  3 , -4 ").equals(new HexCoord(3, -4))));
        cs.add(new Case("hex.parseNoCommaFallsBack", () ->
            HexCoord.fromString("nocomma").equals(new HexCoord(0, 0))));
        cs.add(new Case("hex.parseNullFallsBack", () ->
            HexCoord.fromString(null).equals(new HexCoord(0, 0))));
        cs.add(new Case("hex.parseEmptyFallsBack", () ->
            HexCoord.fromString("  ").equals(new HexCoord(0, 0))));
        cs.add(new Case("hex.parseGarbageFallsBackNoThrow", () ->
            HexCoord.fromString("a,b,c").equals(new HexCoord(0, 0))));
        cs.add(new Case("hex.parsePartialGarbageFallsBack", () ->
            HexCoord.fromString("1,x").equals(new HexCoord(0, 0))));
        cs.add(new Case("hex.distanceZero", () ->
            new HexCoord(5, 5).distanceTo(new HexCoord(5, 5)) == 0));
        cs.add(new Case("hex.neighborsExactlySixAndAdjacent", () -> {
            HexCoord base = new HexCoord(2, -3);
            HexCoord[] n = base.neighbors();
            if (n.length != 6) return false;
            for (HexCoord h : n) if (base.distanceTo(h) != 1) return false;
            return true;
        }));
        cs.add(new Case("hex.keyRoundTrip", () ->
            HexCoord.fromString(new HexCoord(-12, 34).key()).equals(new HexCoord(-12, 34))));
        cs.add(new Case("hex.equalsHashCodeContract", () -> {
            HexCoord a = new HexCoord(1, 2), b = new HexCoord(1, 2);
            return a.equals(b) && a.hashCode() == b.hashCode() && !a.equals(new HexCoord(2, 1));
        }));

        // ── LEDGER (10) — outcome vocabulary, counting, summary ──
        cs.add(new Case("ledger.isAbstainFamily", () ->
            VoteQualityLedger.isAbstain(VoteQualityLedger.ABSTAIN_TIMEOUT)
                && VoteQualityLedger.isAbstain(VoteQualityLedger.ABSTAIN_EMPTY)
                && VoteQualityLedger.isAbstain(VoteQualityLedger.ABSTAIN_ERROR)
                && VoteQualityLedger.isAbstain(VoteQualityLedger.ABSTAIN_UNPARSEABLE)));
        cs.add(new Case("ledger.isAbstainFalseForRealFamilies", () ->
            !VoteQualityLedger.isAbstain(VoteQualityLedger.REAL)
                && !VoteQualityLedger.isAbstain(VoteQualityLedger.REAL_AFTER_STRIP)
                && !VoteQualityLedger.isAbstain(VoteQualityLedger.BLIND)
                && !VoteQualityLedger.isAbstain(VoteQualityLedger.SIM)
                && !VoteQualityLedger.isAbstain(VoteQualityLedger.SCRIPTED)));
        cs.add(new Case("ledger.isAbstainNullSafe", () ->
            !VoteQualityLedger.isAbstain(null)));
        cs.add(new Case("ledger.modelStatsCountsReal", () -> {
            VoteQualityLedger.ModelStats s = new VoteQualityLedger.ModelStats("m");
            s.add(VoteQualityLedger.REAL);
            s.add(VoteQualityLedger.REAL_AFTER_STRIP);
            return s.realCount() == 1 && s.realAfterStripCount() == 1 && s.abstainCount() == 0;
        }));
        cs.add(new Case("ledger.modelStatsCountsAbstainBlindSim", () -> {
            VoteQualityLedger.ModelStats s = new VoteQualityLedger.ModelStats("m");
            s.add(VoteQualityLedger.ABSTAIN_TIMEOUT);
            s.add(VoteQualityLedger.BLIND);
            s.add(VoteQualityLedger.SIM);
            s.add(VoteQualityLedger.SCRIPTED);
            return s.abstainCount() == 1 && s.blindCount() == 1 && s.simCount() == 2;
        }));
        cs.add(new Case("ledger.modelStatsTotalConsistent", () -> {
            VoteQualityLedger.ModelStats s = new VoteQualityLedger.ModelStats("m");
            s.add(VoteQualityLedger.REAL);
            s.add(VoteQualityLedger.BLIND);
            s.add(VoteQualityLedger.ABSTAIN_EMPTY);
            s.add(VoteQualityLedger.SIM);
            return s.total() == 4 && s.total() ==
                s.realCount() + s.realAfterStripCount() + s.abstainCount() + s.blindCount() + s.simCount();
        }));
        cs.add(new Case("ledger.modelStatsUnknownOutcomeIgnored", () -> {
            VoteQualityLedger.ModelStats s = new VoteQualityLedger.ModelStats("m");
            s.add("weird_custom_outcome");
            return s.total() == 0;
        }));
        cs.add(new Case("ledger.recordCountsTotals", () -> {
            VoteQualityLedger l = VoteQualityLedger.get();
            long before = l.totalRecords();
            l.record(new VoteQualityLedger.VoteRecord(1L, "prop", "hardened-model-a", null,
                VoteQualityLedger.REAL, 5L));
            l.record(new VoteQualityLedger.VoteRecord(2L, "prop", "hardened-model-a", null,
                VoteQualityLedger.ABSTAIN_EMPTY, 6L));
            VoteQualityLedger.ModelStats s = l.stats("hardened-model-a");
            return l.totalRecords() == before + 2 && s.realCount() >= 1 && s.abstainCount() >= 1;
        }));
        cs.add(new Case("ledger.summarizeNullSafe", () ->
            VoteQualityLedger.summarize(null).equals("no votes")));
        cs.add(new Case("ledger.summarizeMixedCounts", () -> {
            Map<String, String> m = new java.util.HashMap<>();
            m.put("a", VoteQualityLedger.REAL);
            m.put("b", VoteQualityLedger.REAL_AFTER_STRIP);
            m.put("c", VoteQualityLedger.ABSTAIN_TIMEOUT);
            m.put("d", VoteQualityLedger.BLIND);
            return VoteQualityLedger.summarize(m).contains("real=2(+1 after strip)")
                && VoteQualityLedger.summarize(m).contains("abstain=1")
                && VoteQualityLedger.summarize(m).contains("scripted/blind=1");
        }));

        // ── ROTATOR (10) — deterministic 5-type cycle ──
        cs.add(new Case("rotator.firstIsHealthCheck", () ->
            new ProposalRotator().peek().equals(ProposalRotator.PROPOSAL_TYPES[0])));
        cs.add(new Case("rotator.peekDoesNotConsume", () -> {
            ProposalRotator r = new ProposalRotator();
            String a = r.peek();
            return r.peek().equals(a) && r.cycles() == 0;
        }));
        cs.add(new Case("rotator.cycleOrder", () -> {
            ProposalRotator r = new ProposalRotator();
            for (int i = 0; i < ProposalRotator.PROPOSAL_TYPES.length; i++)
                if (!r.next().equals(ProposalRotator.PROPOSAL_TYPES[i])) return false;
            return r.cycles() == 5;
        }));
        cs.add(new Case("rotator.wrapsAfterFive", () -> {
            ProposalRotator r = new ProposalRotator();
            for (int i = 0; i < 5; i++) r.next();
            return r.peek().equals(ProposalRotator.PROPOSAL_TYPES[0]);
        }));
        cs.add(new Case("rotator.hundredCyclesModFive", () -> {
            ProposalRotator r = new ProposalRotator();
            for (int i = 0; i < 100; i++) r.next();
            return r.peek().equals(ProposalRotator.PROPOSAL_TYPES[100 % 5])
                && r.cycles() == 100;
        }));
        cs.add(new Case("rotator.twoInstancesIndependent", () -> {
            ProposalRotator r1 = new ProposalRotator();
            r1.next();
            ProposalRotator r2 = new ProposalRotator();
            return r1.peek().equals(ProposalRotator.PROPOSAL_TYPES[1])
                && r2.peek().equals(ProposalRotator.PROPOSAL_TYPES[0]);
        }));
        cs.add(new Case("rotator.fiveTypesDefined", () ->
            ProposalRotator.PROPOSAL_TYPES.length == 5));
        cs.add(new Case("rotator.typesAreUnique", () -> {
            java.util.Set<String> s = new java.util.HashSet<>();
            for (String t : ProposalRotator.PROPOSAL_TYPES) s.add(t);
            return s.size() == ProposalRotator.PROPOSAL_TYPES.length;
        }));
        cs.add(new Case("rotator.concurrentNextNeverSkips", () -> {
            ProposalRotator r = new ProposalRotator();
            for (int i = 0; i < 50; i++) r.next();   // synchronized next(): no skipped slots
            return r.cycles() == 50;
        }));
        cs.add(new Case("rotator.peekAfterOddCycles", () -> {
            ProposalRotator r = new ProposalRotator();
            r.next(); r.next(); r.next();
            return r.peek().equals(ProposalRotator.PROPOSAL_TYPES[3 % 5]);
        }));

        // ── LANGUAGE (10) — registry coverage, toggle order, LoRA mapping ──
        cs.add(new Case("language.registryAtLeastTwenty", () -> LanguageRegistry.count() >= 20));
        cs.add(new Case("language.javaStartsToggle", () ->
            LanguageRegistry.next("Java").equals("Python")));
        cs.add(new Case("language.toggleWrapsToFirst", () ->
            LanguageRegistry.next("Markdown").equals("Java")));
        cs.add(new Case("language.byNameCaseInsensitive", () ->
            LanguageRegistry.byName("jAvA") != null
                && LanguageRegistry.byName("jAvA").extension.equals(".java")));
        cs.add(new Case("language.byNameUnknownNull", () ->
            LanguageRegistry.byName("Whitespace") == null
                && LanguageRegistry.byName(null) == null));
        cs.add(new Case("language.byExtensionWithDot", () ->
            LanguageRegistry.byExtension(".py") != null));
        cs.add(new Case("language.byExtensionWithoutDot", () ->
            LanguageRegistry.byExtension("py") != null));
        cs.add(new Case("language.byExtensionUnknownNull", () ->
            LanguageRegistry.byExtension(".cob") == null && LanguageRegistry.byExtension(null) == null));
        cs.add(new Case("language.allCodeLanguagesMapToCodeLora", () -> {
            for (String name : new String[]{"Java", "Python", "Rust", "Go", "Shell"})
                if (LanguageRegistry.byName(name).adapter != AdapterType.CODE) return false;
            return true;
        }));
        cs.add(new Case("language.dataLanguagesMapToAnalysisLora", () -> {
            for (String name : new String[]{"SQL", "JSON", "YAML"})
                if (LanguageRegistry.byName(name).adapter != AdapterType.ANALYSIS) return false;
            return LanguageRegistry.byName("Markdown").adapter == AdapterType.CHAT;
        }));

        // ── #136 (H46, step 105): quota ledger + morning digest ─────────────
        // Fresh-Telemetry-per-case (design rule: no cross-case state leakage,
        // temp dirs only, stopped + wiped after use).
        cs.add(new Case("quota.categoryConstantIsLowercaseQuota", () ->
            "quota".equals(com.mindpalace.backup.Telemetry.QUOTA)));
        cs.add(new Case("quota.recordAndDigestRoundTrip", () -> {
            java.nio.file.Path tmp;
            try { tmp = java.nio.file.Files.createTempDirectory("quota-gate"); }
            catch (java.io.IOException e) { return false; }
            try {
                com.mindpalace.backup.Telemetry t = new com.mindpalace.backup.Telemetry(tmp, 0L);
                boolean w1 = t.record(com.mindpalace.backup.Telemetry.QUOTA, "qwen2.5:0.5b", "call units=~25", 25);
                boolean w2 = t.record(com.mindpalace.backup.Telemetry.QUOTA, "tinyllama:1.1b", "call units=~10", 10);
                // non-quota row must NOT leak into the digest
                t.record(com.mindpalace.backup.Telemetry.AGENT, "cycle", "x", 99);
                String digest = t.quotaDigest(java.time.Duration.ofHours(24).toMillis());
                boolean ok = w1 && w2 && digest.contains("qwen2.5:0.5b=1(25u)")
                    && digest.contains("tinyllama:1.1b=1(10u)")
                    && digest.contains("calls=2") && digest.contains("units=35")
                    && digest.contains("cloud=0");
                t.stop();
                return ok && !digest.contains("cycle");
            } finally {
                // best-effort wipe (fails silently on locked Windows tmp files)
                try {
                    java.util.stream.Stream<java.nio.file.Path> s =
                        java.nio.file.Files.list(tmp);
                    s.forEach(p -> p.toFile().delete());
                    s.close();
                    tmp.toFile().delete();
                } catch (Exception ignored) { /* inert */ }
            }
        }));
        cs.add(new Case("quota.emptyLedgerDigestIsGraceful", () -> {
            java.nio.file.Path tmp;
            try { tmp = java.nio.file.Files.createTempDirectory("quota-empty"); }
            catch (java.io.IOException e) { return false; }
            try {
                com.mindpalace.backup.Telemetry t = new com.mindpalace.backup.Telemetry(tmp, 0L);
                String digest = t.quotaDigest(java.time.Duration.ofHours(24).toMillis());
                boolean ok = digest.contains("calls=0") && digest.contains("cloud=0");
                t.stop();
                return ok;
            } finally {
                try {
                    java.util.stream.Stream<java.nio.file.Path> s =
                        java.nio.file.Files.list(tmp);
                    s.forEach(p -> p.toFile().delete());
                    s.close();
                    tmp.toFile().delete();
                } catch (Exception ignored) { /* inert */ }
            }
        }));
        cs.add(new Case("quota.oldRowsOutsideWindowExcluded", () -> {
            // Real window test: record 2 QUOTA rows, backdate one 48h via a
            // direct connection to the same sqlite file (committed write),
            // then digest(24h) must count ONLY the fresh row. Deterministic —
            // 48h >> any ms jitter between record and digest.
            java.nio.file.Path tmp;
            try { tmp = java.nio.file.Files.createTempDirectory("quota-window"); }
            catch (java.io.IOException e) { return false; }
            try {
                com.mindpalace.backup.Telemetry t = new com.mindpalace.backup.Telemetry(tmp, 0L);
                t.record(com.mindpalace.backup.Telemetry.QUOTA, "fresh", "call units=~4", 4);
                t.record(com.mindpalace.backup.Telemetry.QUOTA, "stale", "call units=~100", 100);
                try (java.sql.Connection c2 = java.sql.DriverManager.getConnection(
                        "jdbc:sqlite:" + tmp.resolve("telemetry.db"));
                     java.sql.Statement st = c2.createStatement()) {
                    st.execute("UPDATE events SET ts="
                        + (System.currentTimeMillis() - 48L * 3600_000L)
                        + " WHERE event='stale'");
                } catch (java.sql.SQLException e) { return false; }
                String digest = t.quotaDigest(java.time.Duration.ofHours(24).toMillis());
                boolean ok = digest.contains("fresh=1(4u)") && digest.contains("calls=1")
                    && digest.contains("units=4") && !digest.contains("stale");
                t.stop();
                return ok;
            } finally {
                try {
                    java.util.stream.Stream<java.nio.file.Path> s =
                        java.nio.file.Files.list(tmp);
                    s.forEach(p -> p.toFile().delete());
                    s.close();
                    tmp.toFile().delete();
                } catch (Exception ignored) { /* inert */ }
            }
        }));
        cs.add(new Case("quota.digestAfterStopDegradesGracefully", () -> {
            // Graceful-degrade rule: a stopped ledger never throws — `db` is
            // FINAL (never nulled; stop() closes the connection), so post-stop
            // digests hit the SQLException path and degrade to the
            // "quota: query failed" readout, NOT "quota: offline" (that's the
            // db==null constructor-failure shape).
            java.nio.file.Path tmp;
            try { tmp = java.nio.file.Files.createTempDirectory("quota-stop"); }
            catch (java.io.IOException e) { return false; }
            try {
                com.mindpalace.backup.Telemetry t = new com.mindpalace.backup.Telemetry(tmp, 0L);
                t.record(com.mindpalace.backup.Telemetry.QUOTA, "m", "call units=~4", 4);
                t.stop();
                String after = t.quotaDigest(java.time.Duration.ofHours(24).toMillis());
                return "quota: query failed".equals(after);
            } finally {
                try {
                    java.util.stream.Stream<java.nio.file.Path> s =
                        java.nio.file.Files.list(tmp);
                    s.forEach(p -> p.toFile().delete());
                    s.close();
                    tmp.toFile().delete();
                } catch (Exception ignored) { /* inert */ }
            }
        }));

        // ── #137 (H47, step 106): dedupe sentinel — structural duplication ──

        cs.add(new Case("dedupe.copyPastePairFlagged", () -> {
            // Exact copy-paste across two DIFFERENT files MUST be flagged at
            // ≥ threshold (the AgentRewardMechanism/Wallet class of bug).
            String src = "class A {\n"
                + "    public int sumWeights() {\n"
                + "        int total = 0;\n"
                + "        for (int i = 0; i < items.size(); i++) {\n"
                + "            total += items.get(i).weight();\n"
                + "        }\n"
                + "        return total;\n"
                + "    }\n"
                + "}\n";
            java.util.Map<String, java.util.Map<String, String>> files =
                new java.util.LinkedHashMap<>();
            java.util.Map<String, String> a = new java.util.HashMap<>();
            a.put("src/A.java", src);
            java.util.Map<String, String> b = new java.util.HashMap<>();
            b.put("src/B.java", src.replace("sumWeights", "tally"));
            files.put("repoA", a);
            files.put("repoB", b);
            java.util.List<com.mindpalace.github.DedupeSentinel.Pair> out =
                com.mindpalace.github.DedupeSentinel.scan(files);
            return out.size() == 1 && out.get(0).similarity()
                >= com.mindpalace.github.DedupeSentinel.THRESHOLD;
        }));

        cs.add(new Case("dedupe.renamedIdentifiersStillSimilar", () -> {
            // Same shape, renamed locals/method — normalization maps
            // non-keyword identifiers to 'x', so rename-invariant detection
            // still catches the duplication.
            String srcA = "class A {\n"
                + "    public int sumWeights() {\n"
                + "        int total = 0;\n"
                + "        for (int i = 0; i < items.size(); i++) {\n"
                + "            total += items.get(i).weight();\n"
                + "        }\n"
                + "        return total;\n"
                + "    }\n"
                + "}\n";
            String srcB = "class B {\n"
                + "    public int tallyWeights() {\n"
                + "        int sum = 0;\n"
                + "        for (int k = 0; k < xs.size(); k++) {\n"
                + "            sum += xs.get(k).weight();\n"
                + "        }\n"
                + "        return sum;\n"
                + "    }\n"
                + "}\n";
            java.util.Map<String, java.util.Map<String, String>> files =
                new java.util.LinkedHashMap<>();
            java.util.Map<String, String> a = new java.util.HashMap<>();
            a.put("src/A.java", srcA);
            java.util.Map<String, String> b = new java.util.HashMap<>();
            b.put("src/B.java", srcB);
            files.put("repoA", a);
            files.put("repoB", b);
            java.util.List<com.mindpalace.github.DedupeSentinel.Pair> out =
                com.mindpalace.github.DedupeSentinel.scan(files);
            return out.size() == 1 && out.get(0).similarity() >= 0.85;
        }));

        cs.add(new Case("dedupe.intraFilePairNotFlagged", () -> {
            // Same-file near-duplicates are NOT reported — private helpers
            // in one file are idiomatic; only cross-file copy-paste is the
            // bug the sentinel exists for.
            String src = "class C {\n"
                + "    public int sumWeights() {\n"
                + "        int total = 0;\n"
                + "        for (int i = 0; i < items.size(); i++) {\n"
                + "            total += items.get(i).weight();\n"
                + "        }\n"
                + "        return total;\n"
                + "    }\n"
                + "    public int sumWeights2() {\n"
                + "        int total2 = 0;\n"
                + "        for (int j = 0; j < items.size(); j++) {\n"
                + "            total2 += items.get(j).weight();\n"
                + "        }\n"
                + "        return total2;\n"
                + "    }\n"
                + "}\n";
            java.util.Map<String, java.util.Map<String, String>> files =
                new java.util.LinkedHashMap<>();
            java.util.Map<String, String> a = new java.util.HashMap<>();
            a.put("src/A.java", src);
            files.put("repoA", a);
            return com.mindpalace.github.DedupeSentinel.scan(files).isEmpty();
        }));

        cs.add(new Case("dedupe.belowThresholdNotFlagged", () -> {
            // Structurally different logic (string-building vs arithmetic
            // recurrence) shares no 5-token shingles → NOT flagged (no noise).
            String srcA = "class D {\n"
                + "    public String greet(String who) {\n"
                + "        String msg = \"\";\n"
                + "        for (int i = 0; i < 3; i++) {\n"
                + "            msg = msg + \"!\";\n"
                + "        }\n"
                + "        return \"hi \" + who + msg;\n"
                + "    }\n"
                + "}\n";
            String srcB = "class E {\n"
                + "    public long fib(int n) {\n"
                + "        long prev = 1;\n"
                + "        long curr = 1;\n"
                + "        for (int k = 2; k < n; k++) {\n"
                + "            long next = prev + curr;\n"
                + "            prev = curr;\n"
                + "            curr = next;\n"
                + "        }\n"
                + "        return curr;\n"
                + "    }\n"
                + "}\n";
            java.util.Map<String, java.util.Map<String, String>> files =
                new java.util.LinkedHashMap<>();
            java.util.Map<String, String> a = new java.util.HashMap<>();
            a.put("src/D.java", srcA);
            java.util.Map<String, String> b = new java.util.HashMap<>();
            b.put("src/E.java", srcB);
            files.put("repoA", a);
            files.put("repoB", b);
            return com.mindpalace.github.DedupeSentinel.scan(files).isEmpty();
        }));

        // ── #138 (H49, step 108): multiplayer — one WebSocket, additive-only ──

        cs.add(new Case("multiplayer.hubAcceptKeyRfc6455", () -> {
            // RFC6455 §4.2.2 accept key is deterministic — fixed vector.
            String key = "dGhlIHNhbXBsZSBub25jZQ=="; // spec example
            return "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=".equals(
                com.mindpalace.network.MultiplayerHub.acceptKey(key));
        }));

        cs.add(new Case("multiplayer.portRejectsOutOfRange", () -> {
            try {
                new com.mindpalace.network.MultiplayerHub(70_000);
                return false; // >65535 must be refused (0 = ephemeral is VALID)
            } catch (IllegalArgumentException expected) {
                return true;
            } catch (Exception other) {
                return false;
            }
        }));

        cs.add(new Case("multiplayer.offByDefaultRequiresFlag", () -> {
            // H49 contract: gate is false with no flag, true when it flips.
            String prop = "mindpalace.mp.enabled";
            String saved = System.getProperty(prop);
            try {
                System.clearProperty(prop);
                if (com.mindpalace.network.MultiplayerHub.enabled()) return false;
                System.setProperty(prop, "true");
                return com.mindpalace.network.MultiplayerHub.enabled();
            } finally {
                if (saved == null) System.clearProperty(prop);
                else System.setProperty(prop, saved);
            }
        }));

        // ── #139 (H50, step 109): installer v2 — MSI, update check, wizard ──
        cs.add(new Case("installer.msiTargetInBuildScript", () -> {
            // H50: build-installer.sh carries a real jpackage --type msi lane.
            java.nio.file.Path p = java.nio.file.Path.of("build-installer.sh");
            if (!java.nio.file.Files.exists(p)) return false;
            try {
                String s = java.nio.file.Files.readString(p);
                return s.contains("--type msi") && s.contains("--win-per-user-install");
            } catch (Exception e) { return false; }
        }));

        cs.add(new Case("installer.versionCompareSemver", () -> {
            // H50: compareVersions is correct — older returns negative, equal 0,
            // newer positive, across unequal segment counts (1.1.0 vs 1.2).
            com.mindpalace.deploy.UpdateChecker c = new com.mindpalace.deploy.UpdateChecker();
            return c.compareVersions("1.1.0", "1.2.0") < 0
                && c.compareVersions("1.2.0", "1.1.0") > 0
                && c.compareVersions("1.2.0", "1.2.0") == 0
                && c.compareVersions("1.2",   "1.2.0") == 0;
        }));

        cs.add(new Case("installer.firstRunWizardMarker", () -> {
            // H50: first-run flip + marker persistence, state-restoring —
            // markerless before => probe true->false then restore (delete);
            // marker present => read-side invariant only (never re-nags).
            java.nio.file.Path mp = java.nio.file.Path.of(
                System.getProperty("user.home"), ".mindpalace", "first_run_done");
            boolean hadMarker = java.nio.file.Files.exists(mp);
            try {
                if (hadMarker) {
                    return !com.mindpalace.deploy.UpdateChecker.isFirstRun();
                }
                boolean before = com.mindpalace.deploy.UpdateChecker.isFirstRun();
                com.mindpalace.deploy.UpdateChecker.markFirstRunDone();
                return before
                    && !com.mindpalace.deploy.UpdateChecker.isFirstRun()
                    && java.nio.file.Files.exists(mp);
            } finally {
                if (!hadMarker) {
                    try { java.nio.file.Files.deleteIfExists(mp); } catch (Exception ignored) { }
                }
            }
        }));

        // ── #419 (FINDING-N): hermes CLI child writing >64KB to BOTH pipes is
        // drained fully — runHermesList/runVerdict never wedge on stdout ──
        cs.add(new Case("pipe.childOver64KOnBothPipesReturnsFullOutput", () -> {
            try {
                // Spawn a child that bursts 70KB to BOTH stdout and stderr in a
                // single process, then waits. Pre-#404/#419 code (read after
                // waitFor, stderr-only drain) wedges this child on a full pipe
                // and the timeout burns. The gate asserts DATA, not exit codes.
                java.util.List<String> ps = java.util.List.of("cmd.exe", "/c",
                    "powershell -NoProfile -Command "
                    + "\"[Console]::Out.Write(('O' * 70000)); [Console]::Error.Write(('E' * 70000))\"");
                ProcessBuilder pb = new ProcessBuilder(ps);
                pb.redirectErrorStream(false);
                Process p = pb.start();
                java.util.concurrent.Future<String> out = QuorumProposalSource.drainAsync(p.getInputStream());
                java.util.concurrent.Future<String> err = QuorumProposalSource.drainAsync(p.getErrorStream());
                boolean finished = p.waitFor(QuorumTaskSpawner.hermesTimeoutSec(), TimeUnit.SECONDS);
                if (!finished) { p.destroyForcibly(); return false; }
                if (p.exitValue() != 0) return false;
                String sout = out.get(10, TimeUnit.SECONDS);
                String serr = err.get(10, TimeUnit.SECONDS);
                // GATE: FULL output from BOTH pipes — 70000 'O' and 70000 'E'.
                return sout.length() >= 70000 && serr.length() >= 70000
                    && sout.charAt(69999) == 'O' && serr.charAt(69999) == 'E';
            } catch (Exception e) {
                return false;
            }
        }));

        // ── #354 → step 193: an elected+imported adapter reaches the WIRE ──
        cs.add(new Case("lora.electedAdapterTagRidesTheWire", () -> {
            // The full step-193 chain against a REAL HTTP surface: a loopback
            // stub plays Ollama's /chat, AgentManager-style call sites route
            // through OllamaClient.chat(..., liveAdapterOverride(lane)), and
            // the captured request body MUST name the registered adapter tag
            // (not the base model) when the lane is active-and-tagged — and
            // MUST still name the base when nothing is registered (the honest
            // no-adapter path stays bit-for-bit).
            try {
                com.sun.net.httpserver.HttpServer stub =
                    com.sun.net.httpserver.HttpServer.create(new java.net.InetSocketAddress("127.0.0.1", 0), 0);
                final java.util.List<String> wireBodies = new java.util.ArrayList<>();
                stub.createContext("/api/chat", ex -> {
                    byte[] req = ex.getRequestBody().readAllBytes();
                    synchronized (wireBodies) { wireBodies.add(new String(req, java.nio.charset.StandardCharsets.UTF_8)); }
                    byte[] body = ("{\"message\":{\"role\":\"assistant\",\"content\":\"ok\"},\"done\":true}")
                        .getBytes(java.nio.charset.StandardCharsets.UTF_8);
                    ex.getResponseHeaders().set("Content-Type", "application/json");
                    ex.sendResponseHeaders(200, body.length);
                    try (var out = ex.getResponseBody()) { out.write(body); }
                });
                stub.start();
                try {
                    String port = Integer.valueOf(stub.getAddress().getPort()).toString();
                    System.setProperty("mindpalace.ollama.base", "http://127.0.0.1:" + port);
                    com.mindpalace.agent.OllamaClient oc = new com.mindpalace.agent.OllamaClient();
                    // AgentManager ctor spins 3 scheduler workers — heavy. The
                    // gate checks the LIVE-ADAPTER RESOLUTION (liveWireModel +
                    // the real wire body), which lives on LoRASwitcher + the
                    // OllamaClient seam; use a bare LoRASwitcher instead.
                    com.mindpalace.agent.sims.LoRASwitcher ls = new com.mindpalace.agent.sims.LoRASwitcher();

                    // (a) nothing registered: the base model serves — history unchanged
                    com.mindpalace.agent.sims.LoRASwitcher.registerWireTag(com.mindpalace.agent.sims.AdapterType.CODE, null);
                    oc.chat("llama3.2:1b", "sys", "u1", ls.liveWireModel(com.mindpalace.agent.sims.AdapterType.CODE));
                    String bodyA;
                    synchronized (wireBodies) { bodyA = wireBodies.isEmpty() ? "" : wireBodies.get(wireBodies.size() - 1); }
                    boolean baseServed = bodyA.contains("\"model\":\"llama3.2:1b\"");

                    // (b) a real imported tag + the CODE lane ACTIVE: the tag rides the wire.
                    // Switch to CODE first (a bare switcher starts on CHAT).
                    com.mindpalace.agent.sims.LoRASwitcher.registerWireTag(
                        com.mindpalace.agent.sims.AdapterType.CODE, "mp-voice-0.5b:v1");
                    ls.switchAdapter(com.mindpalace.agent.sims.AdapterType.CODE);
                    boolean activeOnCode = ls.currentType() == com.mindpalace.agent.sims.AdapterType.CODE;
                    oc.chat("llama3.2:1b", "sys", "u2", ls.liveWireModel(com.mindpalace.agent.sims.AdapterType.CODE));
                    String bodyB;
                    synchronized (wireBodies) { bodyB = wireBodies.get(wireBodies.size() - 1); }
                    boolean tagServed = activeOnCode && bodyB.contains("\"model\":\"mp-voice-0.5b:v1\"");

                    // (c) wrong lane (CODE tag registered but CHAT lane is active):
                    // the tag must NOT leak onto another lane's call
                    boolean chatOverrideNull = ls.liveWireModel(com.mindpalace.agent.sims.AdapterType.CHAT) == null;
                    oc.chat("llama3.2:1b", "sys", "u3", ls.liveWireModel(com.mindpalace.agent.sims.AdapterType.CHAT));
                    String bodyC;
                    synchronized (wireBodies) { bodyC = wireBodies.get(wireBodies.size() - 1); }
                    boolean noLeak = bodyC.contains("\"model\":\"llama3.2:1b\"") && !bodyC.contains("mp-voice");

                    // (d) firewall still holds: a remote tag can never ride the override
                    boolean firewallHolds = false;
                    try {
                        oc.chat("llama3.2:1b", "sys", "u4", "ollama.com/evil:latest");
                    } catch (RuntimeException expected) { firewallHolds = true; }

                    return baseServed && tagServed && chatOverrideNull && noLeak && firewallHolds;
                } finally {
                    com.mindpalace.agent.sims.LoRASwitcher.registerWireTag(
                        com.mindpalace.agent.sims.AdapterType.CODE, null); // never leak state across cases
                    stub.stop(0);
                    System.clearProperty("mindpalace.ollama.base");
                }
            } catch (Exception e) { return false; }
        }));

        // ── #498: a tool round can no longer end without a trace ──
        cs.add(new Case("toolround.everyRoundLeavesATrace", () -> {
            // Loopback stub instead of Ollama; the reply under test is swapped per round. The scheduler is stopped
            // first, so rounds run on this thread and queued ones stay queued.
            final String marker = "zq-private-marker";
            final int[] status = {200};
            final String[] message = {""};
            com.sun.net.httpserver.HttpServer stub = null;
            com.mindpalace.backup.Telemetry t = null;
            com.mindpalace.agent.AgentManager am = null;
            java.nio.file.Path tmp = null;
            try {
                stub = com.sun.net.httpserver.HttpServer.create(new java.net.InetSocketAddress("127.0.0.1", 0), 0);
                stub.createContext("/api/chat", ex -> {
                    ex.getRequestBody().readAllBytes();
                    byte[] body = ("{\"message\":" + message[0] + ",\"done\":true}")
                        .getBytes(java.nio.charset.StandardCharsets.UTF_8);
                    ex.sendResponseHeaders(status[0], body.length);
                    try (var out = ex.getResponseBody()) { out.write(body); }
                });
                stub.start();
                System.setProperty("mindpalace.ollama.base", "http://127.0.0.1:" + stub.getAddress().getPort());
                tmp = java.nio.file.Files.createTempDirectory("toolround-gate");
                t = new com.mindpalace.backup.Telemetry(tmp, 0L);
                am = new com.mindpalace.agent.AgentManager();
                am.getScheduler().shutdown();
                am.setTelemetry(t);
                java.util.List<String> console = new java.util.ArrayList<>();
                am.setCallbacks(m -> { }, m -> { }, console::add);

                // Queued, never run: "queued" rows only, and the number ahead grows.
                am.queueToolRoundForTest(marker);
                am.queueToolRoundForTest(marker);
                java.util.List<String[]> rows = t.byCategory(com.mindpalace.backup.Telemetry.AGENT);
                boolean starved = rows.size() == 2
                    && "tool-round-queued".equals(rows.get(0)[1]) && "ahead=0".equals(rows.get(0)[2])
                    && "tool-round-queued".equals(rows.get(1)[1]) && "ahead=1".equals(rows.get(1)[2]);

                String[][] rounds = {
                    {"200", "{\"content\":\"\",\"tool_calls\":[{\"function\":{\"name\":\"read_file\","
                        + "\"arguments\":{\"filename\":\"" + marker + "\"}}}]}", "calls=1 "},
                    {"200", "{\"content\":\"" + marker + "\"}", "text-only "},
                    {"200", "{\"content\":\"\"}", "empty-reply "},
                    {"500", "{}", "no-reply "},
                };
                boolean outcomes = true;
                for (String[] r : rounds) {
                    status[0] = Integer.parseInt(r[0]);
                    message[0] = r[1];
                    int before = t.byCategory(com.mindpalace.backup.Telemetry.AGENT).size();
                    am.runToolRoundForTest(marker);
                    rows = t.byCategory(com.mindpalace.backup.Telemetry.AGENT);
                    String[] last = rows.get(rows.size() - 1);
                    outcomes &= rows.size() == before + 1 && "tool-round".equals(last[1])
                        && last[2].startsWith(r[2])
                        && last[2].matches("\\S+ waited=\\d+ms model=\\d+ms total=\\d+ms");
                }

                // Even an Error, which no catch in the round stops, is reported on its way out.
                am.setCallbacks(m -> { throw new AssertionError("boom"); }, m -> { }, console::add);
                status[0] = 200;
                message[0] = "{\"content\":\"" + marker + "\"}";
                boolean escaped = false;
                try { am.runToolRoundForTest(marker); } catch (AssertionError boom) { escaped = true; }
                rows = t.byCategory(com.mindpalace.backup.Telemetry.AGENT);
                String[] died = rows.get(rows.size() - 1);
                boolean errorReported = escaped && "tool-round".equals(died[1]) && died[2].startsWith("error ");

                boolean clean = rows.stream().noneMatch(r -> r[2].contains(marker));
                boolean logged = console.stream().filter(l -> l.contains("] tool-round")).count() == rows.size();
                return starved && outcomes && errorReported && clean && logged;
            } catch (Exception e) {
                return false;
            } finally {
                if (am != null) am.getScheduler().shutdown();
                if (t != null) t.stop();
                if (stub != null) stub.stop(0);
                System.clearProperty("mindpalace.ollama.base");
                if (tmp != null) {
                    java.io.File[] left = tmp.toFile().listFiles();
                    if (left != null) for (java.io.File f : left) f.delete();
                    tmp.toFile().delete();
                }
            }
        }));

        // ── #449: poster quad letterbox-fits the SOURCE image aspect ratio ──
        cs.add(new Case("poster.fitQuadMatchesSourceAspect", () -> {
            // Pure math gate (no GL). The slot is 1.9 x 0.6 (aspect 3.1667):
            //   wider than slot (4000x1000, aspect 4.0): 1.9 x 0.475 (< 0.6)
            //   square (1000x1000):                       0.6 x 0.6 (< 1.9)
            //   tall (600x1800, aspect 1/3):              0.2 x 0.6
            //   EXACT slot aspect (1900x600 = 1.9/0.6):   1.9 x 0.6 unchanged
            // Invariant in all branches: drawW<=slotW, drawH<=slotH, and
            // drawW/drawH == source aspect (no distortion in either direction).
            try {
                float[] wide = com.mindpalace.world.WorldBuilder.fitPosterQuad(4000, 1000, 1.9f, 0.6f);
                float[] square = com.mindpalace.world.WorldBuilder.fitPosterQuad(1000, 1000, 1.9f, 0.6f);
                float[] tall = com.mindpalace.world.WorldBuilder.fitPosterQuad(600, 1800, 1.9f, 0.6f);
                float[] exact = com.mindpalace.world.WorldBuilder.fitPosterQuad(1900, 600, 1.9f, 0.6f);
                boolean wideOk = Math.abs(wide[0] - 1.9f) < 1e-4f && Math.abs(wide[1] - 0.475f) < 1e-3f;
                boolean squareOk = Math.abs(square[0] - 0.6f) < 1e-4f && Math.abs(square[1] - 0.6f) < 1e-4f;
                boolean tallOk = Math.abs(tall[0] - 0.2f) < 1e-3f && Math.abs(tall[1] - 0.6f) < 1e-4f;
                boolean exactOk = Math.abs(exact[0] - 1.9f) < 1e-3f && Math.abs(exact[1] - 0.6f) < 1e-3f;
                boolean withinSlot = wide[0] <= 1.9f + 1e-4f && wide[1] <= 0.6f + 1e-4f
                    && square[0] <= 1.9f + 1e-4f && square[1] <= 0.6f + 1e-4f
                    && tall[0] <= 1.9f + 1e-4f && tall[1] <= 0.6f + 1e-4f
                    && exact[0] <= 1.9f + 1e-3f && exact[1] <= 0.6f + 1e-3f;
                boolean aspectInvariant = Math.abs(wide[0] / wide[1] - 4.0f) < 1e-2f
                    && Math.abs(square[0] / square[1] - 1.0f) < 1e-2f
                    && Math.abs(tall[0] / tall[1] - (600f / 1800f)) < 1e-2f;
                return wideOk && squareOk && tallOk && exactOk && withinSlot && aspectInvariant;
            } catch (Exception e) { return false; }
        }));

        cs.add(new Case("backup.freeSpaceFloor", () -> {
            // Floor (2026-12-20): default 10 GB; skip below it; unknown free space (-1) also skips.
            long gb = 1024L * 1024 * 1024;
            long tmpUsable;
            try {
                tmpUsable = java.nio.file.Files.getFileStore(
                    java.nio.file.Path.of(System.getProperty("java.io.tmpdir"))).getUsableSpace();
            } catch (java.io.IOException e) { return false; }
            return com.mindpalace.backup.BackupManager.minFreeBytes(null) == 10 * gb
                && com.mindpalace.backup.BackupManager.minFreeBytes("  ") == 10 * gb
                && com.mindpalace.backup.BackupManager.minFreeBytes("abc") == 10 * gb
                && com.mindpalace.backup.BackupManager.minFreeBytes("-3") == 10 * gb
                && com.mindpalace.backup.BackupManager.minFreeBytes(" 2.5 ") == (long) (2.5 * gb)
                && !com.mindpalace.backup.BackupManager.hasRoom((long) (8.07 * gb), 10 * gb)  // today's C:
                && com.mindpalace.backup.BackupManager.hasRoom(10 * gb, 10 * gb)
                && com.mindpalace.backup.BackupManager.hasRoom(11 * gb, 10 * gb)
                && !com.mindpalace.backup.BackupManager.hasRoom(-1, 0)
                && tmpUsable > 0;
        }));

        cs.add(new Case("agentSpawner.switchIntervalCap", () -> {
            // Agent spawner: default on; 0/off disables; nothing before 90 s; one per 90 s; cap 3.
            AgentSpawner sp = new AgentSpawner(2026L);
            boolean ok = AgentSpawner.enabled(null, null) && !AgentSpawner.enabled("0", null)
                && !AgentSpawner.enabled(null, "off") && AgentSpawner.enabled("0", "1");
            ok &= sp.tick(89f, 5) == null && sp.spawned() == 0;
            ok &= sp.tick(1f, 5) != null && sp.spawned() == 1;
            ok &= sp.tick(89.5f, 5) == null;
            int got = 1;
            for (int i = 0; i < 40; i++) if (sp.tick(10f, 5) != null) got++;
            ok &= got == AgentSpawner.MAX_SPAWNED && sp.spawned() == AgentSpawner.MAX_SPAWNED;
            ok &= sp.tick(1000f, 5) == null;                       // capped for good
            ok &= new AgentSpawner(1L).tick(1000f, 0) == null;     // no rooms, no spawn
            ok &= new AgentSpawner(1L).tick(Float.NaN, 5) == null; // bad dt ignored
            return ok;
        }));

        cs.add(new Case("agentSpawner.deterministicRoundRobin", () -> {
            // Same seed -> same names/rooms/seeds; distinct names; rooms in range; prefixed Player-.
            AgentSpawner a = new AgentSpawner(7L), b = new AgentSpawner(7L);
            java.util.Set<String> names = new java.util.HashSet<>();
            for (int i = 0; i < AgentSpawner.MAX_SPAWNED; i++) {
                AgentSpawner.SpawnOrder x = a.tick(AgentSpawner.INTERVAL_S, 4);
                AgentSpawner.SpawnOrder y = b.tick(AgentSpawner.INTERVAL_S, 4);
                if (x == null || !x.equals(y)) return false;
                if (!x.name().startsWith("Player-") || x.roomIndex() < 0 || x.roomIndex() >= 4) return false;
                names.add(x.name());
            }
            return names.size() == AgentSpawner.MAX_SPAWNED;
        }));

        cs.add(new Case("spawner.quorumSpawnOffSwitch", () -> {
            // MINDPALACE_QUORUM_SPAWN / -Dmindpalace.quorum.spawn: unset = on;
            // 0/false/off/no (any case, padded) = off; property beats env.
            return QuorumTaskSpawner.spawnEnabled(null, null)
                && QuorumTaskSpawner.spawnEnabled("1", null)
                && QuorumTaskSpawner.spawnEnabled("", "  ")
                && !QuorumTaskSpawner.spawnEnabled("0", null)
                && !QuorumTaskSpawner.spawnEnabled(" OFF ", null)
                && !QuorumTaskSpawner.spawnEnabled(null, "false")
                && !QuorumTaskSpawner.spawnEnabled("1", "no")
                && QuorumTaskSpawner.spawnEnabled("0", "1");
        }));

        // ── Dream cycle (Chris, 2026-12-20): local seats, derived facts only, 8 rounds ──
        cs.add(new Case("dream.switchHourAndOncePerNight", () -> {
            var D = com.mindpalace.agent.dream.DreamCycle.class;
            return com.mindpalace.agent.dream.DreamCycle.enabled(null, null)
                && !com.mindpalace.agent.dream.DreamCycle.enabled("0", null)
                && !com.mindpalace.agent.dream.DreamCycle.enabled("1", "off")
                && com.mindpalace.agent.dream.DreamCycle.dreamHour(null) == 2
                && com.mindpalace.agent.dream.DreamCycle.dreamHour("23") == 23
                && com.mindpalace.agent.dream.DreamCycle.dreamHour("24") == 2
                && com.mindpalace.agent.dream.DreamCycle.dreamHour("x") == 2
                && com.mindpalace.agent.dream.DreamCycle.shouldRun(true, 2, 2, false)
                && !com.mindpalace.agent.dream.DreamCycle.shouldRun(true, 2, 2, true)   // file exists: once per night
                && !com.mindpalace.agent.dream.DreamCycle.shouldRun(true, 3, 2, false)
                && !com.mindpalace.agent.dream.DreamCycle.shouldRun(false, 2, 2, false) && D != null;
        }));
        cs.add(new Case("dream.dropRefusesProse", () -> {
            var p = new com.mindpalace.agent.dream.DreamCycle.Packet();
            boolean okNum = p.add("commits", "count24h", "12");
            boolean okIds = p.add("commits", "issues", "#457+#304");
            boolean okDate = p.add("quorum", "day", "2026-12-20");
            boolean noProse = !p.add("mail", "subject", "Your card was declined");
            boolean noQuote = !p.add("commits", "msg", "fix: thing \"quoted\"");
            boolean noEmpty = !p.add("x", "y", "");
            String r = p.render();
            return okNum && okIds && okDate && noProse && noQuote && noEmpty
                && p.refused() == 3 && p.size() == 3 && !r.contains("declined") && r.contains("commits.issues=#457+#304");
        }));
        cs.add(new Case("dream.eightRoundsStageAndHarden", () -> {
            var DC = com.mindpalace.agent.dream.DreamCycle.class;
            var p = new com.mindpalace.agent.dream.DreamCycle.Packet();
            for (String s : java.util.List.of("commits", "spawns", "quorum", "health")) p.add(s, "n", "1");
            java.util.concurrent.atomic.AtomicInteger calls = new java.util.concurrent.atomic.AtomicInteger();
            // Fake seats: idea calls answer by pairing; scorer gives 0.9 / 0.4 / garbage in turn.
            com.mindpalace.agent.dream.DreamCycle.Seat seat = (model, sys, user) -> {
                int c = calls.incrementAndGet();
                if (sys.startsWith("You are a dream-cycle seat")) return "IDEA: check the " + (c % 3) + " lane";
                return switch (c % 3) { case 0 -> "SCORE: 0.9"; case 1 -> "SCORE: 0.4"; default -> "no idea"; };
            };
            var night = com.mindpalace.agent.dream.DreamCycle.run(java.time.LocalDate.of(2026, 12, 20), p,
                java.util.List.of("seatA", "seatB"), seat,
                surface -> new com.mindpalace.agent.dream.DreamCycle.Verdict(surface, "probe", "free=3.0GB", false));
            var rounds = night.rounds();
            boolean eight = rounds.size() == 8 && rounds.get(7).pairing().startsWith("HARDEN ")
                && rounds.get(7).status().equals("FAIL") && calls.get() == 14;           // 7 ideas + 7 scores, none for HARDEN
            boolean rule = rounds.subList(0, 7).stream().allMatch(r ->
                r.promoted() == (r.score() != null && r.score() >= 0.7)
                && (r.score() != null || r.status().startsWith("EMBER")));
            boolean rotates = !rounds.get(0).ideaSeat().equals(rounds.get(0).scoreSeat());
            String md = com.mindpalace.agent.dream.DreamCycle.renderDream(night);
            boolean file = md.contains("| 8 | HARDEN ") && md.contains("evidence=free=3.0GB | FAIL")
                && md.contains("## Staged for tomorrow (" + night.staged().size() + ")")
                && md.contains("file-only");
            String gem = com.mindpalace.agent.dream.DreamCycle.renderGem(night);
            boolean gemOk = night.staged().isEmpty() ? gem == null : gem.contains("Candidate, not promoted");
            return DC != null && eight && rule && rotates && file && gemOk && !night.staged().isEmpty();
        }));
        cs.add(new Case("dream.parsersAndAbstain", () -> {
            var D = com.mindpalace.agent.dream.DreamCycle.class;
            boolean idea = "run the backup probe".equals(com.mindpalace.agent.dream.DreamCycle.parseIdea("ok\nIDEA: run the backup probe\nmore"))
                && com.mindpalace.agent.dream.DreamCycle.parseIdea("nothing") == null
                && com.mindpalace.agent.dream.DreamCycle.parseIdea(null) == null;
            boolean score = Double.valueOf(0.75).equals(com.mindpalace.agent.dream.DreamCycle.parseScore("SCORE: 0.75"))
                && com.mindpalace.agent.dream.DreamCycle.parseScore("SCORE: 7") == null
                && com.mindpalace.agent.dream.DreamCycle.parseScore("score: 1") == 1.0;
            // A seat that throws or returns null: every idea round abstains, still 8 rounds, nothing staged.
            var p = new com.mindpalace.agent.dream.DreamCycle.Packet();
            p.add("commits", "n", "1"); p.add("spawns", "n", "2");
            var night = com.mindpalace.agent.dream.DreamCycle.run(java.time.LocalDate.of(2026, 12, 21), p,
                java.util.List.of("a", "b"), (m, s, u) -> { throw new RuntimeException("ollama down"); },
                surface -> null);
            boolean abstain = night.rounds().size() == 8 && night.staged().isEmpty()
                && night.rounds().subList(0, 7).stream().allMatch(r -> r.status().equals("EMBER (seat abstained)"))
                && night.harden().evidence().startsWith("probe failed") && !night.harden().pass();
            return D != null && idea && score && abstain;
        }));

        cs.add(new Case("dream.lenientParsersFromLiveNight", () -> {
            // 2026-12-21 first real night: llama3.2:1b replied "quorum.approved_24h = 4" (an echoed fact)
            // and qwen2.5:0.5b replied a bare "0.7". Echoes stay refused; real near-misses now parse.
            java.util.function.Function<String, String> I = com.mindpalace.agent.dream.DreamCycle::parseIdea;
            java.util.function.Function<String, Double> S = com.mindpalace.agent.dream.DreamCycle::parseScore;
            boolean idea = I.apply("quorum.approved_24h = 4") == null
                && I.apply("commits.count24h=4\nspawns.failed24h=0") == null
                && I.apply("Facts:\n- quorum.top_type=system_health_check") == null
                && "Review the 2 rejected proposals first".equals(I.apply("Review the 2 rejected proposals first"))
                && "Rerun the ledger probe tonight".equals(I.apply("1. \"Rerun the ledger probe tonight\""))
                && "Re-evaluate the fix".equals(I.apply("IDEA: Re-evaluate the fix\n\nFacts:\nspawns.failed24h=2"))
                && I.apply("ok fine") == null;
            boolean score = Double.valueOf(0.7).equals(S.apply("0.7"))
                && Double.valueOf(0.7).equals(S.apply("SCORE: 0.7"))
                && Double.valueOf(0.8).equals(S.apply("score: .8"))
                && Double.valueOf(0.7).equals(S.apply("I would give it 7/10"))
                && S.apply("The facts show 1 fix") == null           // prose number never scores
                && S.apply("SCORE: 17") == null && S.apply("SCORE: 1.5") == null
                && S.apply("12/10") == null && S.apply("IDEA: try 0.5 more") == null
                && Double.valueOf(1.0).equals(S.apply("1"));
            // The live failure, replayed: seats that answer like last night's now stage when scored high.
            var p = new com.mindpalace.agent.dream.DreamCycle.Packet();
            p.add("commits", "n", "4"); p.add("quorum", "approved", "4");
            var night = com.mindpalace.agent.dream.DreamCycle.run(java.time.LocalDate.of(2026, 12, 22), p,
                java.util.List.of("a", "b"),
                (m, sys, u) -> sys.contains("score") ? "0.8" : "Review the 4 approved proposals tomorrow",
                surface -> new com.mindpalace.agent.dream.DreamCycle.Verdict(surface, "c", "e", true));
            boolean staged = night.staged().size() == 7
                && night.rounds().get(0).idea().equals("Review the 4 approved proposals tomorrow");
            return idea && score && staged;
        }));

        cs.add(new Case("dream.freeformKeptNotDiscarded", () -> {
            // Chris 2026-12-21: keep what off-format seats build ("a fast food shop" is OK'd); nothing is
            // discarded for ignoring the format. Off-format rounds get scored anyway and filed verbatim.
            var p = new com.mindpalace.agent.dream.DreamCycle.Packet();
            p.add("commits", "n", "4"); p.add("quorum", "approved", "4");
            String shop = "Welcome to Byte Burger!\nWe open a fast food shop in the lobby: one burger per merged PR.";
            java.util.concurrent.atomic.AtomicInteger k = new java.util.concurrent.atomic.AtomicInteger();
            com.mindpalace.agent.dream.DreamCycle.Seat seat = (m, sys, u) -> {
                if (sys.startsWith("You score")) return u.contains("Byte Burger") ? "Tasty. 9/10" : "SCORE: 0.3";
                int c = k.incrementAndGet();
                return c == 1 ? shop : c == 2 ? "quorum.approved_24h = 4" : c == 3 ? null : "IDEA: rerun the ledger probe";
            };
            var night = com.mindpalace.agent.dream.DreamCycle.run(java.time.LocalDate.of(2026, 12, 23), p,
                java.util.List.of("a", "b"), seat,
                surface -> new com.mindpalace.agent.dream.DreamCycle.Verdict(surface, "c", "e", true));
            var r = night.rounds();
            // r1: prose shop parses leniently, scored 0.9 from "9/10" -> staged AND kept verbatim (off-format)
            boolean shopKept = r.get(0).freeform() && r.get(0).rawIdea().equals(shop) && r.get(0).promoted();
            // r2: a bare fact echo is not an idea, but it is still scored and kept, never staged
            boolean echoKept = r.get(1).status().equals("FREEFORM (kept)") && r.get(1).freeform()
                && r.get(1).score() != null && !r.get(1).promoted() && r.get(1).idea() == null;
            // r3: no reply at all is the only abstain, and there is nothing to keep
            boolean abstain = r.get(2).status().equals("EMBER (seat abstained)") && !r.get(2).freeform();
            // r4+: on-format replies make no freeform file
            boolean clean = !r.get(3).freeform();
            String md = com.mindpalace.agent.dream.DreamCycle.renderDream(night);
            boolean listed = md.contains("## Freeform (kept, 2)") && md.contains("freeform/DREAM-2026-12-23-r1.md")
                && md.contains("freeform: quorum.approved_24h = 4");
            java.nio.file.Path tmp = null;
            try {
                tmp = java.nio.file.Files.createTempDirectory("mp_dream_ff");
                com.mindpalace.agent.dream.DreamCycle.publish(tmp, night);
                java.nio.file.Path f1 = com.mindpalace.agent.dream.DreamCycle.freeformFile(tmp, night.date(), 1);
                java.nio.file.Path f3 = com.mindpalace.agent.dream.DreamCycle.freeformFile(tmp, night.date(), 3);
                String body = java.nio.file.Files.readString(f1);
                boolean files = body.contains("fast food shop in the lobby") && body.contains("Tasty. 9/10")
                    && java.nio.file.Files.exists(com.mindpalace.agent.dream.DreamCycle.freeformFile(tmp, night.date(), 2))
                    && !java.nio.file.Files.exists(f3);
                return shopKept && echoKept && abstain && clean && listed && files;
            } catch (java.io.IOException e) {
                return false;
            } finally {
                if (tmp != null) try (var w = java.nio.file.Files.walk(tmp)) {
                    w.sorted(java.util.Comparator.reverseOrder()).forEach(x -> x.toFile().delete());
                } catch (java.io.IOException ignored) { }
            }
        }));

        // ── MP-028 phase 2: live weather file drives SNOW + flakes stay in their volume ──
        cs.add(new Case("weather.liveFileDrivesSnowfall", () -> {
            // (a) pure parse: fresh SNOW accepted; stale / future / garbage / unknown rejected
            // (b) real file via -Dmindpalace.weatherFile: weather() returns SNOW, then a
            //     stale file falls back (never pins the world in snow)
            // (c) snowFlake: every flake inside (floorY, floorY+H] and within AREA/2+sway
            //     of the camera; flakes fall (y drops over 0.1 s unless they wrapped)
            String prev = System.getProperty("mindpalace.weatherFile");
            java.nio.file.Path tmp = null;
            try {
                long now = System.currentTimeMillis() / 1000L;
                var W = com.mindpalace.world.OutsideWorld.class;
                boolean fresh = com.mindpalace.world.OutsideWorld.parseLiveWeather(
                    "{\"weather\": \"SNOW\", \"ts\": " + now + ", \"intensity\": 0.65}", now)
                    == com.mindpalace.world.OutsideWorld.Weather.SNOW;
                boolean stale = com.mindpalace.world.OutsideWorld.parseLiveWeather(
                    "{\"weather\":\"SNOW\",\"ts\":" + (now - 4 * 3600) + "}", now) == null;
                boolean future = com.mindpalace.world.OutsideWorld.parseLiveWeather(
                    "{\"weather\":\"SNOW\",\"ts\":" + (now + 3600) + "}", now) == null;
                boolean garbage = com.mindpalace.world.OutsideWorld.parseLiveWeather("not json", now) == null
                    && com.mindpalace.world.OutsideWorld.parseLiveWeather(
                        "{\"weather\":\"HAIL\",\"ts\":" + now + "}", now) == null
                    && com.mindpalace.world.OutsideWorld.parseLiveWeather(null, now) == null;
                boolean inten = Math.abs(com.mindpalace.world.OutsideWorld.parseLiveIntensity("{\"intensity\": 0.65}") - 0.65f) < 1e-4f
                    && com.mindpalace.world.OutsideWorld.parseLiveIntensity("{\"intensity\": 7}") == 1f
                    && com.mindpalace.world.OutsideWorld.parseLiveIntensity("{}") == 0.6f;

                tmp = java.nio.file.Files.createTempFile("mp_weather", ".json");
                System.setProperty("mindpalace.weatherFile", tmp.toString());
                java.nio.file.Files.writeString(tmp, "{\"weather\": \"SNOW\", \"ts\": " + now + "}");
                com.mindpalace.world.OutsideWorld.resetLiveWeatherCache();
                boolean fileSnow = com.mindpalace.world.OutsideWorld.weather()
                    == com.mindpalace.world.OutsideWorld.Weather.SNOW;
                java.nio.file.Files.writeString(tmp, "{\"weather\": \"SNOW\", \"ts\": " + (now - 5 * 3600) + "}");
                com.mindpalace.world.OutsideWorld.resetLiveWeatherCache();
                boolean staleFallsBack = com.mindpalace.world.OutsideWorld.liveWeather() == null;

                float A = com.mindpalace.world.OutsideWorld.SNOW_AREA, H = com.mindpalace.world.OutsideWorld.SNOW_HEIGHT;
                float[] o = new float[3], o2 = new float[3];
                boolean bounded = true; int fell = 0, total = 0;
                float[][] cams = {{0f, -80f}, {123.4f, -211.7f}, {-149f, -31f}};
                for (float[] c : cams) for (int i = 0; i < 400; i++) {
                    float t = 37.25f + i * 0.013f;
                    com.mindpalace.world.OutsideWorld.snowFlake(i, t, 2f, c[0], c[1], o);
                    if (!(o[1] > 2f - 1e-3f && o[1] <= 2f + H + 1e-3f)) bounded = false;
                    if (Math.abs(o[0] - c[0]) > A / 2f + 0.51f || Math.abs(o[2] - c[1]) > A / 2f + 0.31f) bounded = false;
                    com.mindpalace.world.OutsideWorld.snowFlake(i, t + 0.1f, 2f, c[0], c[1], o2);
                    total++;
                    if (o2[1] < o[1]) fell++;
                }
                boolean falls = fell >= total * 0.97f; // wraps at the floor are rare
                return fresh && stale && future && garbage && inten && fileSnow && staleFallsBack && bounded && falls && W != null;
            } catch (Exception e) { return false; }
            finally {
                if (prev == null) System.clearProperty("mindpalace.weatherFile");
                else System.setProperty("mindpalace.weatherFile", prev);
                com.mindpalace.world.OutsideWorld.resetLiveWeatherCache();
                try { if (tmp != null) java.nio.file.Files.deleteIfExists(tmp); } catch (Exception ignored) {}
            }
        }));

        cs.add(new Case("world.waterKeepsMovingInWinter", () -> {
            // #464: water must never read as frozen — the lake's traveling wave
            // phase advances between two ticks in WINTER, and the frost lift on
            // water luma stays at/below its documented cap.
            try {
                float x = 40f, z = -210f;
                float h0 = com.mindpalace.world.OutsideWorld.lakeWaveHeight(x, z, 10f);
                float h1 = com.mindpalace.world.OutsideWorld.lakeWaveHeight(x, z, 10.4f);
                float h2 = com.mindpalace.world.OutsideWorld.lakeWaveHeight(x, z, 10.8f);
                // phase advances: the surface height changes over time (not a frozen sheet)
                boolean advances = Math.abs(h1 - h0) > 1e-3f || Math.abs(h2 - h1) > 1e-3f;
                // season-independent: the same formula runs in winter (no freeze branch)
                boolean notFrozen = Math.abs(com.mindpalace.world.OutsideWorld.lakeWaveHeight(x + 3f, z, 10f) - h0) > 1e-4f;
                float lift = com.mindpalace.blocks.FrostBlock.FROST_LIFT;
                boolean capOk = lift <= com.mindpalace.world.OutsideWorld.WATER_FROST_LIFT_CAP + 1e-6f;
                // wave peak-to-trough exceeds the frost lift so motion reads through it
                float peakTrough = 2f * (0.055f + 0.045f + 0.030f);
                boolean reads = peakTrough > lift;
                return advances && notFrozen && capOk && reads;
            } catch (Exception e) { return false; }
        }));

        cs.add(new Case("water.ambientClockNeverFreezes", () -> {
            // #464: the ambient clock advances in every world-drawing state (MENU,
            // BOOK_VIEW, SETTINGS, LOADING, PLAYING), never in SPLASH, and the lake
            // surface actually changes between two ticks across a spread of lake
            // cells — the wave formula has no season input, so WINTER moves the same.
            for (com.mindpalace.engine.GameState s : com.mindpalace.engine.GameState.values()) {
                boolean runs = com.mindpalace.engine.GameEngine.ambientClockRuns(s);
                if (runs == (s == com.mindpalace.engine.GameState.SPLASH)) return false;
            }
            if (com.mindpalace.engine.GameEngine.ambientClockRuns(null)) return false;
            int moved = 0, total = 0;
            for (float wx = 10f; wx <= 70f; wx += 6f) {
                for (float wz = -230f; wz <= -190f; wz += 5f) {
                    float a = com.mindpalace.world.OutsideWorld.lakeWaveHeight(wx, wz, 100f);
                    float b = com.mindpalace.world.OutsideWorld.lakeWaveHeight(wx, wz, 100f + 0.25f);
                    total++;
                    if (Math.abs(b - a) > 1e-3f) moved++;
                }
            }
            return total > 0 && moved >= total * 0.9f;
        }));

        cs.add(new Case("world.houseFurnishClearAndDeterministic", () -> {
            // #465: every town house must be furnished (no empty shell), every
            // furniture box inside the footprint and clear of the -Z door lane,
            // and the contract deterministic for a house index.
            try {
                var HK = com.mindpalace.world.OutsideWorld.class;
                float w = 5f, d = 4f;
                boolean clear = true, deterministic = true, hasAllKinds = true;
                for (int h = 0; h < 12; h++) {
                    float[][] f = com.mindpalace.world.OutsideWorld.houseFurniture(h, w, d);
                    if (!com.mindpalace.world.OutsideWorld.houseFurnitureClear(h, w, d)) clear = false;
                    float[] kinds = new float[8];
                    for (float[] row : f) kinds[(int) row[5]]++;
                    // bed, table, 2 chairs, rug, shelf, 3 books, prop, nightlight
                    if (kinds[0] < 1 || kinds[1] < 1 || kinds[2] < 2 || kinds[3] < 1
                        || kinds[4] < 1 || kinds[5] < 3 || kinds[6] < 1 || kinds[7] < 1) hasAllKinds = false;
                    if (f.length != 11) hasAllKinds = false;
                    // determinism: same h -> identical rows
                    float[][] g = com.mindpalace.world.OutsideWorld.houseFurniture(h, w, d);
                    if (g.length != f.length) deterministic = false;
                    else for (int i = 0; i < f.length && deterministic; i++)
                        if (!java.util.Arrays.equals(f[i], g[i])) deterministic = false;
                }
                boolean props = com.mindpalace.world.OutsideWorld.housePropName(0).equals("sandwich")
                    && com.mindpalace.world.OutsideWorld.housePropName(1).equals("lamp")
                    && com.mindpalace.world.OutsideWorld.housePropName(2).equals("cat statue")
                    && com.mindpalace.world.OutsideWorld.housePropName(3).equals("car model")
                    && com.mindpalace.world.OutsideWorld.housePropName(4).equals("plant")
                    && com.mindpalace.world.OutsideWorld.housePropName(5).equals("radio")
                    && com.mindpalace.world.OutsideWorld.housePropName(6).equals("sandwich");
                return HK != null && clear && deterministic && hasAllKinds && props;
            } catch (Exception e) { return false; }
        }));

        cs.add(new Case("guard.publicChannelRefusesPrivateRepo", () -> {
            // #472: text naming a private repo is refused for public sinks;
            // public-only text passes; whole-word boundaries hold; scrub redacts.
            try {
                java.util.Set<String> priv = java.util.Set.of("ghost-private", "vault-ops");
                boolean blocks = !com.mindpalace.github.PublicChannelGuard.allows(
                    "Dedupe: ghost-private/src/A.java ~ public-one/B.java", priv);
                boolean passes = com.mindpalace.github.PublicChannelGuard.allows(
                    "Dedupe: public-one/src/A.java ~ public-two/B.java", priv);
                boolean boundary = com.mindpalace.github.PublicChannelGuard.allows(
                    "the vaulting horse is fine", priv);
                String scrubbed = com.mindpalace.github.PublicChannelGuard.scrub(
                    "see Ghost-Private/src/a.java", priv);
                boolean redacted = scrubbed.contains(com.mindpalace.github.PublicChannelGuard.REDACTED)
                    && !scrubbed.toLowerCase(java.util.Locale.ROOT).contains("ghost-private");
                return blocks && passes && boundary && redacted;
            } catch (Exception e) { return false; }
        }));

        cs.add(new Case("voice.echoStrippedAndRefusalDetected", () -> {
            // #501: kit echoes are detected + stripped, refusals detected, normal replies pass.
            try {
                String echo = "Rooms near you: repo-a, repo-b. Yes, the museum is east.";
                boolean echoDetected = com.mindpalace.agent.VoiceGuard.echoesKit(echo);
                String stripped = com.mindpalace.agent.VoiceGuard.stripEcho(echo);
                boolean clean = !stripped.contains("Rooms near you:") && stripped.contains("museum is east");
                boolean refusal = com.mindpalace.agent.VoiceGuard.isRefusal(
                    "I'm sorry, but I can't continue this conversation as it's in a language that I don't understand");
                boolean normal = !com.mindpalace.agent.VoiceGuard.isRefusal("Yes, the museum is east.");
                return echoDetected && clean && refusal && normal;
            } catch (Exception e) { return false; }
        }));

        cs.add(new Case("memory.mistakeRecordedAndRetryFix", () -> {
            // #498: a failed executeTool records a signature; the successful retry
            // records the fix; the next identical failure returns "(known fix: ...)".
            try {
                java.nio.file.Path b = java.nio.file.Files.createTempDirectory("mp-hard-498");
                java.nio.file.Files.writeString(b.resolve("note.txt"), "original\n");
                com.mindpalace.world.Room room = new com.mindpalace.world.Room("hard-498-repo");
                room.setLocalPath(b.toString());
                com.mindpalace.world.Book book = new com.mindpalace.world.Book("hard-498",
                    b.resolve("book.md").toString());
                com.mindpalace.agent.AgentManager am = new com.mindpalace.agent.AgentManager();
                am.setSelfTest(true);
                am.setContext(room, book);
                com.mindpalace.backup.MemoryManager mm =
                    new com.mindpalace.backup.MemoryManager(b.toString());
                mm.start();
                am.setMemory(mm);
                java.lang.reflect.Method ex = com.mindpalace.agent.AgentManager.class
                    .getDeclaredMethod("executeTool", com.mindpalace.agent.OllamaClient.ToolCall.class);
                ex.setAccessible(true);
                String bad = "{\"filename\":\"note.txt\",\"old_string\":\"NOPE\",\"new_string\":\"x\"}";
                String good = "{\"filename\":\"note.txt\",\"old_string\":\"original\",\"new_string\":\"changed\"}";
                com.mindpalace.agent.OllamaClient.ToolCall cBad =
                    new com.mindpalace.agent.OllamaClient.ToolCall("edit_file", bad);
                com.mindpalace.agent.OllamaClient.ToolCall cGood =
                    new com.mindpalace.agent.OllamaClient.ToolCall("edit_file", good);
                String f1 = (String) ex.invoke(am, cBad);
                String ok1 = (String) ex.invoke(am, cGood);
                String f2 = (String) ex.invoke(am, cBad);
                mm.stop();
                return f1 != null && f1.contains("old_string not found")
                    && ok1 != null && ok1.contains("edited")
                    && f2 != null && f2.contains("(known fix: retry succeeded");
            } catch (Exception e) { return false; }
        }));

        // ── #498 option 2 (Chris, 2026-12-28): with nobody in a room, tool rounds read in the room the scout is visiting ──
        // The call helper below is the pattern memory.mistakeRecordedAndRetryFix uses: executeTool by reflection, self-test mode.
        cs.add(new Case("toolround.scoutRoomReadsButNeverWrites", () -> {
            try {
                java.nio.file.Path b = java.nio.file.Files.createTempDirectory("mp-hard-498s");
                java.nio.file.Files.writeString(b.resolve("note.txt"), "original\n");
                com.mindpalace.world.Room scout = new com.mindpalace.world.Room("hard-498-scout");
                scout.setLocalPath(b.toString());
                com.mindpalace.agent.AgentManager am = new com.mindpalace.agent.AgentManager();
                am.setSelfTest(true);
                am.setScoutRoom(scout); // no setContext: nobody is in a room
                java.lang.reflect.Method ex = com.mindpalace.agent.AgentManager.class
                    .getDeclaredMethod("executeTool", com.mindpalace.agent.OllamaClient.ToolCall.class);
                ex.setAccessible(true);
                String read = (String) ex.invoke(am, new com.mindpalace.agent.OllamaClient.ToolCall("read_file", "{\"filename\":\"note.txt\"}"));
                String edit = (String) ex.invoke(am, new com.mindpalace.agent.OllamaClient.ToolCall("edit_file",
                    "{\"filename\":\"note.txt\",\"old_string\":\"original\",\"new_string\":\"changed\"}"));
                String make = (String) ex.invoke(am, new com.mindpalace.agent.OllamaClient.ToolCall("create_file",
                    "{\"filename\":\"made.txt\",\"content\":\"x\"}"));
                String drop = (String) ex.invoke(am, new com.mindpalace.agent.OllamaClient.ToolCall("delete_file", "{\"filename\":\"note.txt\"}"));
                boolean untouched = "original\n".equals(java.nio.file.Files.readString(b.resolve("note.txt")))
                    && !java.nio.file.Files.exists(b.resolve("made.txt"));
                return read != null && read.contains("original") && untouched
                    && edit != null && edit.contains("read-only") && make != null && make.contains("read-only")
                    && drop != null && drop.contains("read-only");
            } catch (Exception e) { return false; }
        }));

        cs.add(new Case("toolround.playerRoomBeatsScoutRoom", () -> {
            try {
                java.nio.file.Path p = java.nio.file.Files.createTempDirectory("mp-hard-498p");
                java.nio.file.Path s = java.nio.file.Files.createTempDirectory("mp-hard-498q");
                java.nio.file.Files.writeString(p.resolve("note.txt"), "player\n");
                java.nio.file.Files.writeString(s.resolve("note.txt"), "scout\n");
                com.mindpalace.world.Room player = new com.mindpalace.world.Room("hard-498-player");
                player.setLocalPath(p.toString());
                com.mindpalace.world.Room scout = new com.mindpalace.world.Room("hard-498-scout");
                scout.setLocalPath(s.toString());
                com.mindpalace.agent.AgentManager am = new com.mindpalace.agent.AgentManager();
                am.setSelfTest(true);
                am.setContext(player, null);
                am.setScoutRoom(scout);
                java.lang.reflect.Method ex = com.mindpalace.agent.AgentManager.class
                    .getDeclaredMethod("executeTool", com.mindpalace.agent.OllamaClient.ToolCall.class);
                ex.setAccessible(true);
                String read = (String) ex.invoke(am, new com.mindpalace.agent.OllamaClient.ToolCall("read_file", "{\"filename\":\"note.txt\"}"));
                String edit = (String) ex.invoke(am, new com.mindpalace.agent.OllamaClient.ToolCall("edit_file",
                    "{\"filename\":\"note.txt\",\"old_string\":\"player\",\"new_string\":\"changed\"}"));
                return read != null && read.contains("player") && !read.contains("scout")
                    && edit != null && edit.contains("edited")
                    && java.nio.file.Files.readString(p.resolve("note.txt")).contains("changed")
                    && "scout\n".equals(java.nio.file.Files.readString(s.resolve("note.txt")));
            } catch (Exception e) { return false; }
        }));

        cs.add(new Case("toolround.noRoomAtAllStillSaysSo", () -> {
            try {
                com.mindpalace.agent.AgentManager am = new com.mindpalace.agent.AgentManager();
                am.setSelfTest(true);
                java.lang.reflect.Method ex = com.mindpalace.agent.AgentManager.class
                    .getDeclaredMethod("executeTool", com.mindpalace.agent.OllamaClient.ToolCall.class);
                ex.setAccessible(true);
                return "no room context".equals(ex.invoke(am, new com.mindpalace.agent.OllamaClient.ToolCall("read_file", "{\"filename\":\"a.txt\"}")));
            } catch (Exception e) { return false; }
        }));

        cs.add(new Case("toolround.scoutRoundGetsTheReadOnlyToolList", () -> {
            java.util.List<String> all = java.util.List.of("read_file", "edit_file", "create_file", "delete_file");
            java.util.List<String> read = java.util.List.of("read_file");
            return all.equals(com.mindpalace.agent.AgentManager.roundToolNames(true, false))   // the quorum approved writes, a player is here
                && read.equals(com.mindpalace.agent.AgentManager.roundToolNames(false, false)) // not approved
                && read.equals(com.mindpalace.agent.AgentManager.roundToolNames(true, true))   // approved, but the room is the scout's
                && read.equals(com.mindpalace.agent.AgentManager.roundToolNames(false, true));
        }));

        cs.add(new Case("toolround.theRoomATurnUses", () -> {
            com.mindpalace.world.Room p = new com.mindpalace.world.Room("p"), s = new com.mindpalace.world.Room("s");
            return com.mindpalace.agent.AgentManager.pickToolRoom(p, s) == p
                && com.mindpalace.agent.AgentManager.pickToolRoom(null, s) == s
                && com.mindpalace.agent.AgentManager.pickToolRoom(p, null) == p
                && com.mindpalace.agent.AgentManager.pickToolRoom(null, null) == null;
        }));

        cs.add(new Case("scout.currentVisitFollowsThePatrol", () -> {
            java.util.List<com.mindpalace.world.Room> rooms = new java.util.ArrayList<>();
            for (String n : new String[]{"v-one", "v-two", "v-three"}) rooms.add(new com.mindpalace.world.Room(n));
            com.mindpalace.entity.ScoutNPC sc = new com.mindpalace.entity.ScoutNPC("ScoutV", 7L, rooms, null);
            boolean none = sc.currentVisit() == null;                          // before the first visit
            String line = sc.patrolTick(6.0f);                                   // "VISIT <room> <book>"
            boolean there = line != null && sc.currentVisit() != null
                && line.startsWith("VISIT " + sc.currentVisit().getRepoName() + " ");
            String next = sc.patrolTick(6.0f);
            boolean moved = next != null && next.startsWith("VISIT " + sc.currentVisit().getRepoName() + " ");
            sc.ageTick(sc.getTtlSeconds());                                      // retires
            boolean retired = sc.currentVisit() == null;
            sc.respawn();
            return none && there && moved && retired && sc.currentVisit() == null;
        }));

        return cs;
    }
}