package com.mindpalace.backup;

import java.io.IOException;
import java.nio.file.*;
import java.sql.*;
import java.util.*;

/**
 * Telemetry — the game's unified, append-only event ledger.
 *
 * Every meaningful autonomous event (agent action, quorum vote, DePIN job,
 * genetic evolution tick, issue raise, shop purchase, code write, mistake) is
 * recorded as a timestamped, monotonic, queryable row. This is the "telemetry"
 * the Architect keeps asking for: one stream you can replay to see exactly
 * what the swarm did, when, and in what order.
 *
 * Design (KISS, mirrors MemoryManager):
 *   - SQLite at <dataDir>/telemetry.db, same dir as memory.db + genome.json.
 *   - APPEND-ONLY: rows are never updated or deleted (only theta-pruned).
 *   - PACED: a per-category minimum interval so a runaway agent can't flood
 *     the ledger (cellular pacing — the same idea as the issue stream).
 *   - QUERYABLE: recent(n), byCategory(cat), counts, and a compact summary.
 */
public final class Telemetry {

    /** Event categories — the fixed vocabulary of the swarm. */
    public static final String AGENT   = "agent";
    public static final String QUORUM   = "quorum";
    public static final String DEPIN    = "depin";
    public static final String GENETIC  = "genetic";
    public static final String ISSUE    = "issue";
    public static final String SHOP     = "shop";
    public static final String CODE     = "code";
    public static final String MISTAKE  = "mistake";
    public static final String CHAT     = "chat";   // #501 guide-reply telemetry
    public static final String SYSTEM   = "system";
    /** #136 (H46, step 105): quota ledger — one row per completed model call. */
    public static final String QUOTA    = "quota";

    private final Connection db;
    private final Path dataDir; // #433: kept for dbPath(); the exact ctor arg
    private final Map<String, Long> lastEmit = new HashMap<>();
    private final long minIntervalMs;

    // Theta curve: soft cap on rows; oldest pruned beyond it.
    private static final int THETA_ROWS = 200_000;

    /** The live JDBC connection (null when DB init failed). PUBLIC: #382's
     *  gate (in the sims package) asserts the connection-scoped pragmas
     *  (journal_mode WAL, synchronous=NORMAL, busy_timeout) on THIS handle —
     *  a second connection only proves the header, it cannot see the
     *  per-connection settings. Read-only accessor; the connection itself
     *  stays encapsulated. */
    public Connection dbHandle() { return db; }

    /** #433 (#436 FINDING-V): THIS Telemetry's own db file (the exact path
     *  passed to the JDBC URL at init, null when init failed). BackupManager
     *  identifies ITS live telemetry by this path — a foreign telemetry.db
     *  elsewhere on disk must never be snapshotted over. */
    public Path dbPath() {
        return db != null ? dataDir.resolve("telemetry.db") : null;
    }

    public Telemetry(Path dataDir) {
        this(dataDir, 0L); // 0 = no pacing by default (callers pace explicitly)
    }

    public Telemetry(Path dataDir, long minIntervalMs) {
        this.minIntervalMs = minIntervalMs;
        this.dataDir = dataDir; // #433: exact ctor arg for dbPath()
        Connection c = null;
        try {
            Files.createDirectories(dataDir);
            c = DriverManager.getConnection("jdbc:sqlite:" + dataDir.resolve("telemetry.db"));
            try (Statement st = c.createStatement()) {
                // Freeze fix (2026-11-10): the default rollback journal fsyncs twice per commit, and every record() is an INSERT plus a
                // prune DELETE. On the spinning HDD under a disk queue of ~16 that stalled startup in Telemetry.<init> for minutes (the
                // window went "Not Responding"). WAL + synchronous=NORMAL cuts the fsyncs to a checkpoint; busy_timeout stops a second
                // writer (a bot, a Hermes script) from failing instantly or blocking forever.
                st.execute("PRAGMA busy_timeout=5000");
                try (java.sql.ResultSet rs = st.executeQuery("PRAGMA journal_mode=WAL")) { /* result ignored: stays on the default if the FS refuses WAL */ }
                st.execute("PRAGMA synchronous=NORMAL");
                st.execute("CREATE TABLE IF NOT EXISTS events ("
                    + "id INTEGER PRIMARY KEY AUTOINCREMENT,"
                    + "ts INTEGER NOT NULL,"
                    + "category TEXT NOT NULL,"
                    + "event TEXT NOT NULL,"
                    + "detail TEXT)");
                // H42 (#133): cost column, added idempotently for pre-existing DBs.
                try { st.execute("ALTER TABLE events ADD COLUMN cost REAL"); }
                catch (SQLException alreadyThere) { /* column exists */ }
                st.execute("CREATE INDEX IF NOT EXISTS idx_events_cat ON events(category)");
                st.execute("CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts)");
            }
        } catch (Exception e) {
            System.err.println("[Telemetry] DB init failed: " + e.getMessage());
            c = null;
        }
        this.db = c;
    }

    /**
     * Record an event. Returns true if recorded, false if PACED (suppressed
     * because the same category fired too recently). Append-only: never
     * updates or deletes an existing row.
     */
    public synchronized boolean record(String category, String event, String detail) {
        if (db == null) return false;
        long now = System.currentTimeMillis();
        if (minIntervalMs > 0) {
            Long last = lastEmit.get(category);
            if (last != null && now - last < minIntervalMs) return false; // paced
        }
        lastEmit.put(category, now);
        try (PreparedStatement ps = db.prepareStatement(
                "INSERT INTO events(ts, category, event, detail) VALUES(?,?,?,?)")) {
            ps.setLong(1, now);
            ps.setString(2, category);
            ps.setString(3, event);
            ps.setString(4, detail == null ? null : (detail.length() > 2000 ? detail.substring(0, 2000) : detail));
            ps.executeUpdate();
            prune();
            return true;
        } catch (SQLException e) {
            return false;
        }
    }

    /** Convenience: record with no detail. */
    public boolean record(String category, String event) {
        return record(category, event, null);
    }

    /** H42 (#133): record with an explicit cost figure (units — DePIN
     *  credits, approx tokens, anything bill-shaped). The bill query is
     *  costSummary(); NULL-cost rows (old events) just don't sum in. */
    public boolean record(String category, String event, String detail, double cost) {
        return recordCost(category, event, detail, cost);
    }

    private synchronized boolean recordCost(String category, String event,
                                            String detail, Double cost) {
        if (db == null) return false;
        long now = System.currentTimeMillis();
        if (minIntervalMs > 0) {
            Long last = lastEmit.get(category);
            if (last != null && now - last < minIntervalMs) return false; // paced
        }
        lastEmit.put(category, now);
        try (PreparedStatement ps = db.prepareStatement(
                "INSERT INTO events(ts, category, event, detail, cost) VALUES(?,?,?,?,?)")) {
            ps.setLong(1, now);
            ps.setString(2, category);
            ps.setString(3, event);
            ps.setString(4, detail == null ? null : (detail.length() > 2000 ? detail.substring(0, 2000) : detail));
            if (cost != null) ps.setDouble(5, cost); else ps.setNull(5, java.sql.Types.REAL);
            ps.executeUpdate();
            prune();
            return true;
        } catch (SQLException e) {
            return false;
        }
    }

    /** H42 (#133): the weekly bill — summed cost per category over the last
     *  `windowMs`. "cat=NNNu" lines, cost-free DBs read as "telemetry: none". */
    public synchronized String costSummary(long windowMs) {
        if (db == null) return "telemetry: offline";
        long since = System.currentTimeMillis() - windowMs;
        StringBuilder sb = new StringBuilder();
        double total = 0;
        try (PreparedStatement ps = db.prepareStatement(
                "SELECT category, SUM(cost) FROM events "
                    + "WHERE cost IS NOT NULL AND ts >= ? GROUP BY category ORDER BY 2 DESC")) {
            ps.setLong(1, since);
            try (ResultSet rs = ps.executeQuery()) {
                while (rs.next()) {
                    double v = rs.getDouble(2);
                    total += v;
                    if (sb.length() > 0) sb.append(", ");
                    sb.append(rs.getString(1)).append('=')
                        .append(String.format("%.0f", v)).append('u');
                }
            }
        } catch (SQLException e) {
            return "telemetry: cost query failed";
        }
        if (sb.length() == 0) return "telemetry: no cost rows (window)";
        sb.append(" | total=").append(String.format("%.0f", total)).append('u');
        return sb.toString();
    }

    /**
     * #136 (H46, step 105): the morning quota digest — model-call spend over
     * the last `windowMs` (24h from the daily tick). Counts QUOTA rows with
     * cost > 0 (units ≈ approx tokens, chars/4) plus the cloud/burst lane,
     * which is 0 BY CONSTRUCTION (#135 firewall). Pure read: never writes.
     */
    public synchronized String quotaDigest(long windowMs) {
        if (db == null) return "quota: offline";
        long since = System.currentTimeMillis() - windowMs;
        StringBuilder sb = new StringBuilder();
        long calls = 0;
        double total = 0;
        try (PreparedStatement ps = db.prepareStatement(
                "SELECT event, COUNT(*), SUM(cost) FROM events "
                    + "WHERE category = ? AND ts >= ? GROUP BY event ORDER BY 2 DESC")) {
            ps.setString(1, QUOTA);
            ps.setLong(2, since);
            try (ResultSet rs = ps.executeQuery()) {
                while (rs.next()) {
                    calls += rs.getLong(2);
                    double v = rs.getDouble(3);
                    total += rs.wasNull() ? 0 : v;
                    if (sb.length() > 0) sb.append(", ");
                    sb.append(rs.getString(1)).append('=').append(rs.getLong(2));
                    if (!rs.wasNull()) sb.append('(').append(String.format("%.0f", v)).append('u').append(')');
                }
            }
        } catch (SQLException e) {
            return "quota: query failed";
        }
        sb.append(" | calls=").append(calls)
          .append(" | units=").append(String.format("%.0f", total))
          .append(" | cloud=0 (firewall, #135)");
        return sb.toString();
    }

    /** The N most recent events (newest first). */
    public synchronized List<String[]> recent(int n) {
        List<String[]> out = new ArrayList<>();
        if (db == null) return out;
        try (PreparedStatement ps = db.prepareStatement(
                "SELECT ts, category, event, detail FROM events ORDER BY id DESC LIMIT ?")) {
            ps.setInt(1, n);
            try (ResultSet rs = ps.executeQuery()) {
                while (rs.next()) {
                    out.add(new String[]{String.valueOf(rs.getLong(1)), rs.getString(2),
                        rs.getString(3), rs.getString(4)});
                }
            }
        } catch (SQLException ignored) {}
        return out;
    }

    /** All events in a category (oldest first). */
    public synchronized List<String[]> byCategory(String category) {
        List<String[]> out = new ArrayList<>();
        if (db == null) return out;
        try (PreparedStatement ps = db.prepareStatement(
                "SELECT ts, event, detail FROM events WHERE category=? ORDER BY id")) {
            ps.setString(1, category);
            try (ResultSet rs = ps.executeQuery()) {
                while (rs.next()) {
                    out.add(new String[]{String.valueOf(rs.getLong(1)), rs.getString(2), rs.getString(3)});
                }
            }
        } catch (SQLException ignored) {}
        return out;
    }

    /** Total event count. */
    public synchronized long count() {
        if (db == null) return 0;
        try (Statement st = db.createStatement();
             ResultSet rs = st.executeQuery("SELECT COUNT(*) FROM events")) {
            return rs.next() ? rs.getLong(1) : 0;
        } catch (SQLException e) { return 0; }
    }

    /** Per-category counts, as a compact "cat=count" summary. */
    public synchronized String summary() {
        if (db == null) return "telemetry: offline";
        StringBuilder sb = new StringBuilder();
        try (Statement st = db.createStatement();
             ResultSet rs = st.executeQuery(
                 "SELECT category, COUNT(*) FROM events GROUP BY category ORDER BY 2 DESC")) {
            while (rs.next()) {
                if (sb.length() > 0) sb.append(", ");
                sb.append(rs.getString(1)).append('=').append(rs.getLong(2));
            }
        } catch (SQLException ignored) {}
        return sb.length() == 0 ? "telemetry: empty" : sb.toString();
    }

    /** Theta-curve prune: drop oldest rows beyond the soft cap. */
    private void prune() {
        try (Statement st = db.createStatement()) {
            st.execute("DELETE FROM events WHERE id <= ("
                + "SELECT id FROM events ORDER BY id DESC LIMIT 1 OFFSET " + THETA_ROWS + ")");
        } catch (SQLException ignored) {}
    }

    public void stop() {
        if (db != null) { try { db.close(); } catch (SQLException ignored) {} }
    }

    /**
     * #381 (FINDING-I): backup-safe single-file snapshot. journal_mode=WAL makes
     * telemetry.db a 3-file unit (db, -wal, -shm) whose pieces change at
     * different moments; a file-by-file copy can pair a NEWER db with an OLDER
     * -wal and restore-time replay corrupts the ledger. VACUUM INTO collapses
     * the live unit (including all WAL content) into one fresh, consistent,
     * self-contained file — safe to copy with the ordinary file-by-file path.
     * Returns true on success; false when offline or the VACUUM failed (the
     * caller falls back to skipping this db this crawl — never to a torn copy).
     */
    public synchronized boolean snapshotTo(Path dest) {
        if (db == null) return false;
        try {
            Files.createDirectories(dest.getParent());
            // #426 (FINDING-Q): VACUUM INTO a TEMP sibling, then ATOMIC move
            // over the dest. delete-then-vacuum left a window where the dest
            // did not exist (and a mid-vacuum crash left it truncated) — the
            // swapped-in file, by contrast, is always COMPLETE-or-absent,
            // and REPLACE_EXISTING move is atomic on the same volume.
            Path tmp = dest.resolveSibling(dest.getFileName().toString() + ".tmp");
            Files.deleteIfExists(tmp);
            try (Statement st = db.createStatement()) {
                // sqlite-jdbc: VACUUM INTO returns NO result set — executeQuery()
                // throws "query does not return ResultSet"; Statement.execute()
                // is the correct form (selftest #381 caught exactly this).
                st.execute("VACUUM INTO '" + tmp.toString().replace("'", "''") + "'");
            }
            if (Files.size(tmp) <= 0) return false; // never swap in an empty shell
            Files.move(tmp, dest, StandardCopyOption.REPLACE_EXISTING,
                StandardCopyOption.ATOMIC_MOVE);
            return true;
        } catch (SQLException | IOException e) {
            // AtomicMoveNotSupportedException falls back to a plain move via
            // the catch below too; any failure leaves the PREVIOUS dest
            // intact (better an older consistent snapshot than a torn one).
            System.err.println("[Telemetry] snapshot " + dest + " failed: " + e.getMessage());
            try {
                Path tmp = dest.resolveSibling(dest.getFileName().toString() + ".tmp");
                Files.deleteIfExists(tmp);
            } catch (IOException cleanupIgnored) { }
            return false;
        }
    }
}
