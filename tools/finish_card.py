"""finish_card.py - the deterministic finish step for a Hermes worker card: push the branch, open the PR, complete the card.

  python tools/finish_card.py CARD_ID --worktree PATH [--base main] [--title T] [--body-file F] [--board mindpalace] [--dry-run]
  python tools/finish_card.py selftest

Why: both Hermes workers on 2026-12-13 did their code work and then ran out their 2 h limit before push / PR / `kanban complete`
(slow cloud model, minutes-long worktree git). Those three steps need no model, so a script does them.

Rules:
  - never merges, never force-pushes, never deletes a branch
  - refuses (exit 2) when the worktree has uncommitted changes or no commits ahead of origin/<base>: nothing is pushed or completed
  - reuses an open PR for the branch instead of opening a second one
  - the card is completed only after the push and the PR both succeed; the PR link goes in the card result
  - --dry-run prints the commands it would run and runs none of them
"""
import json, os, subprocess, sys

HERMES = os.path.join(os.environ.get("LOCALAPPDATA", ""), "hermes", "hermes-agent", "venv", "Scripts", "hermes.exe")


def sh(argv, cwd=None):
    r = subprocess.run(argv, cwd=cwd, capture_output=True, text=True)
    return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()


def plan(card, branch, base, title, body_file, board, existing_pr, ahead):
    """PURE. -> list of argv lists, in order. existing_pr is a URL or ''. `ahead` is the commit count ahead of origin/<base>."""
    steps = [["git", "push", "-u", "origin", branch]]
    if not existing_pr:
        steps.append(["gh", "pr", "create", "--head", branch, "--base", base, "--title", title, "--body-file", body_file])
    result = "PR %s (%d commit%s). Not merged." % (existing_pr or "<new PR url>", ahead, "" if ahead == 1 else "s")
    steps.append([HERMES, "kanban", "--board", board, "complete", card, "--result", result])
    return steps


def finish(card, worktree, base="main", title=None, body_file=None, board="mindpalace", dry=False, run=sh):
    code, branch, _ = run(["git", "rev-parse", "--abbrev-ref", "HEAD"], worktree)
    if code or branch in ("", "HEAD", base):
        return 2, "refused: worktree is not on a task branch (%r)" % branch
    code, dirty, _ = run(["git", "status", "--porcelain"], worktree)
    if dirty:
        return 2, "refused: uncommitted changes in the worktree:\n" + dirty[:400]
    run(["git", "fetch", "-q", "origin", base], worktree)
    code, n, err = run(["git", "rev-list", "--count", "origin/%s..HEAD" % base], worktree)
    ahead = int(n) if code == 0 and n.isdigit() else 0
    if ahead == 0:
        return 2, "refused: no commits ahead of origin/%s - nothing to deliver" % base
    code, url, _ = run(["gh", "pr", "list", "--head", branch, "--state", "open", "--json", "url", "--jq", ".[0].url"], worktree)
    existing = url if code == 0 else ""
    if title is None:
        _, title, _ = run(["git", "log", "-1", "--format=%s"], worktree)
    if body_file is None:
        body_file = os.path.join(worktree, ".finish_card_body.md")
        if not dry:
            open(body_file, "w", encoding="utf-8").write("Automated hand-off for card %s.\n\nNot merged; review and run the selftest before merging.\n" % card)
    steps = plan(card, branch, base, title, body_file, board, existing, ahead)
    for s in steps:
        if dry:
            print("DRY:", " ".join(s)); continue
        code, out, err = run(s, worktree)
        if code:
            return 1, "failed: %s\n%s" % (" ".join(s[:3]), (err or out)[:400])
        if s[:3] == ["gh", "pr", "create"] and out:
            steps[-1][-1] = steps[-1][-1].replace("<new PR url>", out.splitlines()[-1])
    return 0, "delivered %s (%s, %d commits ahead)" % (card, branch, ahead)


def selftest():
    n = 0

    def t(name, cond):
        nonlocal n
        print(("PASS " if cond else "FAIL ") + name)
        n += 0 if cond else 1

    p = plan("t_1", "b", "main", "T", "body.md", "bd", "", 3)
    t("new PR: push, create PR, complete (in that order)", [s[0] for s in p] == ["git", "gh", HERMES] and "3 commits" in p[-1][-1])
    p = plan("t_1", "b", "main", "T", "body.md", "bd", "https://x/pr/9", 1)
    t("existing PR reused: no second `gh pr create`", [s[0] for s in p] == ["git", HERMES] and "pr/9" in p[-1][-1] and "(1 commit)" in p[-1][-1])
    t("never merges or force-pushes", not any("merge" in s or "--force" in s or "-f" in s for s in p))

    def fake(table):
        def run(argv, cwd=None):
            for k, v in table.items():
                if k in " ".join(argv):
                    return v
            return (0, "", "")
        return run

    ok = {"rev-parse": (0, "feat", ""), "status": (0, "", ""), "rev-list": (0, "2", ""), "pr list": (0, "", ""), "log -1": (0, "subj", "")}
    t("dry run succeeds and runs nothing", finish("t_1", ".", dry=True, run=fake(ok))[0] == 0)
    t("dirty worktree refused", finish("t_1", ".", dry=True, run=fake(dict(ok, status=(0, " M a.py", ""))))[0] == 2)
    t("no commits ahead refused", finish("t_1", ".", dry=True, run=fake(dict(ok, **{"rev-list": (0, "0", "")})))[0] == 2)
    t("on base branch refused", finish("t_1", ".", dry=True, run=fake(dict(ok, **{"rev-parse": (0, "main", "")})))[0] == 2)
    bad = dict(ok, **{"git push": (1, "", "rejected")})
    t("a failed push stops before the card is completed", finish("t_1", ".", body_file="b.md", run=fake(bad))[0] == 1)
    print("%d failed" % n)
    return 1 if n else 0


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["selftest"]:
        sys.exit(selftest())
    if not a or "--worktree" not in a:
        print(__doc__); sys.exit(2)
    g = lambda k, d=None: a[a.index(k) + 1] if k in a else d
    code, msg = finish(a[0], g("--worktree"), g("--base", "main"), g("--title"), g("--body-file"), g("--board", "mindpalace"), "--dry-run" in a)
    print(msg)
    sys.exit(code)
