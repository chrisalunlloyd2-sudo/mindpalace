"""swarmdb: the proving ground for the swarm's multi-store memory (gemstore, giststore, nmctstore, scriptstore,
rememberwhen, actionstore). Data (vocabulary, store table, decay classes, roster) lives in JSON/JSONL files, not code.
Nothing here is wired into the game; it is exercised only by scripts/test_swarmdb_*.py and the proving-ground runs."""
SCHEMA_VERSION = 1
