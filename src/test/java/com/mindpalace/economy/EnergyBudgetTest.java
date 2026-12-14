package com.mindpalace.economy;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * Zero-network unit tests for the H41 energy ledger (selftest covers it via
 * GameEngine wiring; this pins the pure-ledger behaviour directly).
 * Time is injected everywhere, so nothing here sleeps or touches a clock.
 */
class EnergyBudgetTest {

    private static final long T0 = 1_700_000_000_000L; // arbitrary epoch ms

    @Test
    void dayIndexIsPureFloorDivision() {
        assertEquals(0, EnergyBudget.dayIndex(0, EnergyBudget.DAY_MS));
        assertEquals(1, EnergyBudget.dayIndex(EnergyBudget.DAY_MS, EnergyBudget.DAY_MS));
        // Floor division: negative epochs round down, not toward zero.
        assertEquals(-1, EnergyBudget.dayIndex(-1, EnergyBudget.DAY_MS));
        assertEquals(-1, EnergyBudget.dayIndex(-EnergyBudget.DAY_MS + 1, EnergyBudget.DAY_MS));
    }

    @Test
    void rolloverRestoresAllowanceAndIsIdempotentWithinADay() {
        EnergyBudget b = new EnergyBudget();
        long day1 = T0;
        long day2 = T0 + EnergyBudget.DAY_MS;

        assertTrue(b.maybeRollover(day1), "first roll establishes the ledger");
        assertFalse(b.maybeRollover(day1 + 1_000), "same day: no second rollover");

        b.spend(EnergyBudget.ALLOWANCE_PER_DAY, "test-drain");
        assertTrue(b.degraded());

        assertTrue(b.maybeRollover(day2), "new day rolls the ledger");
        assertFalse(b.maybeRollover(day2), "a second roll on the same day is a no-op");
        b.tick(day2); // tick on an already-rolled day changes nothing
        assertFalse(b.degraded(), "fresh allowance restores full-fat mode");
        assertEquals(EnergyBudget.ALLOWANCE_PER_DAY, b.remaining(), 0.001);
    }

    @Test
    void spendIsRefusedWhenItWouldOverdrawAndZeroIsFree() {
        EnergyBudget b = new EnergyBudget();
        b.maybeRollover(T0);

        assertTrue(b.spend(0, "noop"), "zero-cost spend is always allowed");
        assertFalse(b.spend(EnergyBudget.ALLOWANCE_PER_DAY + 0.5, "overdraw"));
        // A refused spend must not have charged anything.
        assertEquals(EnergyBudget.ALLOWANCE_PER_DAY, b.remaining(), 0.001);
    }

    @Test
    void dripClampsHitchesAndCapsAtAllowance() {
        EnergyBudget b = new EnergyBudget();
        b.maybeRollover(T0);

        // The first drip after a rollover has dt = 0 (stamp was set by the roll).
        b.drip(10.0, T0);
        assertEquals(0.0, EnergyBudget.ALLOWANCE_PER_DAY - b.remaining(), 0.001);

        // dt is clamped to 250 ms, so a drip 5 s later still burns only 10 u/s * 0.25 s.
        b.drip(10.0, T0 + 5_000);
        assertEquals(2.5, EnergyBudget.ALLOWANCE_PER_DAY - b.remaining(), 0.001,
            "5 s gap clamped to the 250 ms ceiling");

        // A 10-minute hitch is clamped the same way: one more 2.5 units, not 6000.
        b.drip(10.0, T0 + 5_000 + 600_000);
        double spentAfterClamp = EnergyBudget.ALLOWANCE_PER_DAY - b.remaining();
        assertEquals(5.0, spentAfterClamp, 0.001, "hitch drip clamped to 250ms");

        // Drip caps at the allowance, never goes negative in remaining().
        b.drip(1_000_000.0, T0 + 610_000);
        assertEquals(0.0, b.remaining(), 0.001);
        assertTrue(b.degraded());
    }

    @Test
    void degradeEdgeFiresOnlyOnTransitions() {
        EnergyBudget b = new EnergyBudget();
        b.maybeRollover(T0);

        assertFalse(b.degradeEdge(), "first healthy read is not an edge");
        b.spend(EnergyBudget.ALLOWANCE_PER_DAY, "drain");
        assertTrue(b.degradeEdge(), "healthy -> degraded is an edge");
        assertFalse(b.degradeEdge(), "staying degraded is not a new edge");
        b.maybeRollover(T0 + EnergyBudget.DAY_MS);
        assertFalse(b.degraded(), "degraded() is a pure read and never moves the edge state");
        assertTrue(b.degradeEdge(), "degraded -> healthy is an edge, reported on the first read after rollover");
        assertFalse(b.degradeEdge(), "staying healthy is not a new edge");
    }

    @Test
    void scoutRespawnChargesWhileHealthyAndIsRefusedWhenDegraded() {
        EnergyBudget b = new EnergyBudget();
        b.maybeRollover(T0);

        assertTrue(b.tryRespawnScout());
        assertEquals(EnergyBudget.ALLOWANCE_PER_DAY - EnergyBudget.SCOUT_RESPAWN_COST,
            b.remaining(), 0.001);

        // Drain the rest: respawn must be refused while degraded.
        b.spend(b.remaining(), "drain-rest");
        assertTrue(b.degraded());
        assertFalse(b.tryRespawnScout(), "stay retired while the day is spent");
    }
}
