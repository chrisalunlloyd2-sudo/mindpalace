"""worktree_pool.py - keep spare git worktrees ready so a worker spawn does not spend minutes creating one.

  python tools/worktree_pool.py status                 list spares and how many are ready
  python tools/worktree_pool.py fill [--size N]        create spares until N are ready (default 1); slow on this repo, run it in the background
  python tools/worktree_pool.py claim NAME BRANCH      turn one ready spare into .worktrees/NAME on a new branch BRANCH (instant: move + switch -c)
  python tools/worktree_pool.py selftest

Why: Hermes spawns failed or stalled on worktree creation (minutes on this repo, 2026-12-13), and the 2 h card limit pays for that time.

Rules:
  - spares live at .worktrees/pool_<n>, detached at origin/main when created. `claim` never touches a spare that has changes.
  - `claim` fetches nothing and rebases nothing: a spare may be a little behind main; the worker's own branch is the one that counts.
  - never deletes a worktree, never force-removes, never touches a worktree that is not named pool_<n>.
  - `fill` is the only slow command and is safe to re-run: it only adds missing spares.
"""
import os, re, subprocess, sys

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
POOL_RE = re.compile(r"^pool_(\d+)$")


def sh(argv, cwd=None):
    r = subprocess.run(argv, cwd=cwd, capture_output=True, text=True)
    return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()


def spares(wt_dir, listing=os.listdir):
    """PURE-ish. -> sorted list of spare names (pool_<n>) present in the .worktrees dir."""
    try:
        names = listing(wt_dir)
    except OSError:
        return []
    return sorted((n for n in names if POOL_RE.match(n)), key=lambda n: int(POOL_RE.match(n).group(1)))


def missing(have, size):
    """PURE. -> names to create so that `size` spares exist, reusing the lowest free numbers."""
    used = {int(POOL_RE.match(n).group(1)) for n in have}
    out, i = [], 1
    while len(have) + len(out) < size:
        if i not in used:
            out.append("pool_%d" % i)
        i += 1
    return out


def claim_plan(spare, name, branch, wt_dir):
    """PURE. -> the two git commands (cwd = the repo for the first, the new path for the second)."""
    dst = os.path.join(wt_dir, name)
    return [["git", "worktree", "move", os.path.join(wt_dir, spare), dst], ["git", "switch", "-c", branch]], dst


def selftest():
    n = 0

    def t(name, cond):
        nonlocal n
        print(("PASS " if cond else "FAIL ") + name)
        n += 0 if cond else 1

    t("spares: only pool_<n> names, numeric order", spares("x", lambda d: ["t_1", "pool_10", "pool_2", "pool_x", "notes"]) == ["pool_2", "pool_10"])
    t("spares: missing dir is empty", spares("x", lambda d: (_ for _ in ()).throw(OSError())) == [])
    t("missing: fills from empty", missing([], 2) == ["pool_1", "pool_2"])
    t("missing: reuses a freed number", missing(["pool_2"], 2) == ["pool_1"])
    t("missing: already full -> nothing", missing(["pool_1", "pool_2"], 2) == [])
    cmds, dst = claim_plan("pool_1", "t_abc", "mindpalace/t_abc-x", os.path.join("r", ".worktrees"))
    t("claim plan: move then switch -c, never remove", cmds[0][:3] == ["git", "worktree", "move"] and cmds[1][:3] == ["git", "switch", "-c"] and not any("remove" in c for c in cmds))
    t("claim plan: destination is .worktrees/NAME", dst.endswith(os.path.join(".worktrees", "t_abc")))
    print("%d failed" % n)
    return 1 if n else 0


def main(a):
    wt = os.path.join(REPO, ".worktrees")
    if a[:1] == ["status"]:
        have = spares(wt)
        print("ready spares: %d %s" % (len(have), have))
        return 0
    if a[:1] == ["fill"]:
        size = int(a[a.index("--size") + 1]) if "--size" in a else 1
        for name in missing(spares(wt), size):
            print("creating", name, "(slow)...", flush=True)
            code, _, err = sh(["git", "worktree", "add", "-q", "--detach", os.path.join(wt, name), "origin/main"], REPO)
            if code:
                print("failed:", err[:300]); return 1
        print("ready spares:", spares(wt))
        return 0
    if a[:1] == ["claim"] and len(a) >= 3:
        have = spares(wt)
        for sp in have:
            code, dirty, _ = sh(["git", "status", "--porcelain"], os.path.join(wt, sp))
            if code == 0 and not dirty:
                cmds, dst = claim_plan(sp, a[1], a[2], wt)
                if os.path.exists(dst):
                    print("refused: %s already exists" % dst); return 2
                c1, _, e1 = sh(cmds[0], REPO)
                if c1:
                    print("failed to move:", e1[:300]); return 1
                c2, _, e2 = sh(cmds[1], dst)
                if c2:
                    print("moved but could not create the branch:", e2[:300]); return 1
                print(dst); return 0
        print("no clean spare ready; run `fill` first"); return 3
    print(__doc__); return 2


if __name__ == "__main__":
    a = sys.argv[1:]
    sys.exit(selftest() if a[:1] == ["selftest"] else main(a))
