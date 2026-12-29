"""Shared helper for the swarmdb tests: creating a SQLite store costs about 3 s on a loaded disk (the WAL switch and the first
commits fsync), so the six empty stores are built once per machine and cached, and each test copies the files it needs.
The cache key covers the store table and the schema version, so a changed table rebuilds it. Tests that must prove creation
build their own stores for real (see Real* classes)."""
import hashlib
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from swarmdb import SCHEMA_VERSION, stores  # noqa: E402

NAMES = ["gemstore", "giststore", "nmctstore", "scriptstore", "rememberwhen", "actionstore"]


def template_dir():
    key = hashlib.sha1(stores.SPEC_PATH.read_bytes() + str(SCHEMA_VERSION).encode()).hexdigest()[:10]
    final = Path(tempfile.gettempdir()) / f"swarmdb_tpl_{key}"
    if (final / "DONE").exists():
        return final
    tmp = Path(tempfile.mkdtemp(prefix="swarmdb_tpl_build_"))
    for n in NAMES:
        c = stores.connect(n, tmp)
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        c.close()
    for p in tmp.glob("*-wal"):
        p.unlink()
    for p in tmp.glob("*-shm"):
        p.unlink()
    (tmp / "DONE").write_text("ok")
    try:
        os.rename(tmp, final)
    except OSError:
        shutil.rmtree(tmp, ignore_errors=True)
    return final


def copy_stores(dest, names=NAMES):
    src = template_dir()
    for n in names:
        shutil.copyfile(src / f"{n}.sqlite", Path(dest) / f"{n}.sqlite")
