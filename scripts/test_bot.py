#!/usr/bin/env python3
"""
test_bot.py — MindPalace machine-verified proof bot (H265).

Modes:
  --verify-shots DIR   E2E proof: every shot exists, is a valid PNG, and
                       is non-black/non-empty (mean luminance > threshold,
                       unique colors > min). Exit 1 on failure.
  --run-selftest       Launch the frozen jar with --selftest, parse RESULT,
                       write target/selftest_result.json. Exit 1 on FAIL.
      --jar PATH       test this jar instead; the result goes beside it.
      --timeout SEC    kill the self-test after SEC (default 120).
  --steplog            (step 86) post the latest target/selftest_result.json
                       to the step-log issue #9 as evidence. Reads the PAT
                       from git credential manager (same path as scout_bot).
                       Exit 1 on failure to post or missing JSON.
  --stress N           (H29) rapid synthetic teleport/input burst against
                       a LIVE game via the autodrive path — reports CME /
                       freeze detection from game_console.log.

Quota-free: pure stdlib image + subprocess work. No LLM.
"""
import json, os, struct, subprocess, sys, time, zlib
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")

REPO = Path(r"C:/Users/viper/AIGEN_SYS/repos/mindpalace")
JAVA = r"C:/Program Files/Java/jdk-17/bin/java"
JVM = ["-Dprism.order=sw", "-Dprism.vsync=false",
       "-XX:+UseG1GC", "-XX:MaxGCPauseMillis=200", "-Xms256m", "-Xmx768m"]
EXPECTED_LABELS = ["01_spawn_view", "02_rotor_rings", "03_turing_tape",
                   "04_banburismus_gauge", "05_main_hall", "06_room_doorway",
                   "07_todo_crystals", "08_hall_lookback", "09_agents",
                   "10_portal_pad", "11_floor2_picker", "12_nash_fountain",
                   "13_door_prompt", "14_plugboard", "15_forest_path",
                   "16_room_interior", "17_hall_windows", "18_poster_wall",
                   "19_gist_wall", "20_sky", "21_water", "22_mansion_spawn",
                   "23_options_main", "24_options_video", "25_options_controls",
                   "26_options_audio", "27_options_music", "28_options_agents",
                   "29_options_evolution", "30_options_theme",
                   "31_door_mid_dissolve", "32_door_portal_open", "33_door_swirl",
                   "34_gist_wall_p2", "35_bloom_showcase", "36_einstein_campus",
                   "37_lab_hall_interior"]
# shots are written as NN_label_MM.png (waypoint + frame index)


def shot_labels(d):
    """Actual shots on disk — robust to the tour gaining waypoints."""
    return sorted(p.name[:-4] for p in Path(d).glob("[0-9][0-9]_*.png"))


def decode_png(path):
    """Minimal PNG decode → (width, height, pixels[rgb]). Supports the
    screenshots the game writes (8-bit RGB, no interlace)."""
    raw = path.read_bytes()
    if raw[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    pos, w, h, idat, bit_depth, color_type = 8, 0, 0, b"", 8, 2
    while pos < len(raw):
        length = struct.unpack(">I", raw[pos:pos+4])[0]
        ctype = raw[pos+4:pos+8]
        data = raw[pos+8:pos+8+length]
        if ctype == b"IHDR":
            w, h, bit_depth, color_type = struct.unpack(">IIBB", data[:10])
        elif ctype == b"IDAT":
            idat += data
        pos += 12 + length
    if bit_depth != 8 or color_type not in (2, 6):
        return None
    try:
        dec = zlib.decompress(idat)
    except zlib.error:
        return None
    bpp = 3 if color_type == 2 else 4
    stride = w * bpp
    # defilter scanlines
    out = bytearray(w * h * 3)
    prev = bytearray(stride)
    i = 0
    for y in range(h):
        f = dec[i]; i += 1
        line = bytearray(dec[i:i+stride]); i += stride
        if f == 1:
            for x in range(bpp, stride):
                line[x] = (line[x] + line[x-bpp]) & 0xFF
        elif f == 2:
            for x in range(stride):
                line[x] = (line[x] + prev[x]) & 0xFF
        elif f == 3:
            for x in range(stride):
                a = line[x-bpp] if x >= bpp else 0
                line[x] = (line[x] + ((a + prev[x]) >> 1)) & 0xFF
        elif f == 4:
            for x in range(stride):
                a = line[x-bpp] if x >= bpp else 0
                b = prev[x]
                c = prev[x-bpp] if x >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p-a), abs(p-b), abs(p-c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                line[x] = (line[x] + pr) & 0xFF
        for x in range(w):
            out[(y*w+x)*3:(y*w+x)*3+3] = line[x*bpp:x*bpp+3]
        prev = line
    return w, h, bytes(out)


def verify_shots(d):
    d = Path(d)
    ok, report = True, []
    found = shot_labels(d)
    if not found:
        print("NO SHOTS FOUND — E2E tour produced nothing")
        return 1
    for label in EXPECTED_LABELS:
        if not any(f.startswith(label) or f.rsplit("_", 1)[0] == label for f in found):
            report.append(f"MISSING waypoint {label}")
            ok = False
    for fname in found:
        p = d / f"{fname}.png"
        if not p.exists():
            report.append(f"MISSING {label}.png"); ok = False; continue
        r = decode_png(p)
        if r is None:
            report.append(f"UNREADABLE {label}.png"); ok = False; continue
        w, h, px = r
        # sample luminance + unique colors on a sparse grid
        total, n, colors = 0, 0, set()
        for y in range(0, h, max(1, h // 40)):
            for x in range(0, w, max(1, w // 40)):
                o = (y * w + x) * 3
                r8, g8, b8 = px[o], px[o+1], px[o+2]
                total += (r8 + g8 + b8) // 3
                n += 1
                colors.add((r8 // 16, g8 // 16, b8 // 16))
        mean = total / max(n, 1)
        status = "OK" if (mean > 12 and len(colors) > 8) else "BLACK/FLAT"
        report.append(f"{fname}: {w}x{h} mean_lum={mean:.1f} colors={len(colors)} {status}")
        if status != "OK":
            ok = False
    print("\n".join(report))
    (d / "verification.json").write_text(
        json.dumps({"ok": ok, "shots": report,
                    "t": time.strftime("%Y-%m-%d %H:%M:%S")}, indent=2),
        encoding="utf-8")
    print(f"VERIFY {'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


def run_selftest(jar=None, timeout=120):
    out_dir, cwd = REPO / "target", REPO
    if jar is not None:
        jar = Path(jar).resolve()
        if not jar.is_file():
            print(f"no such jar: {jar}")
            return 1
        out_dir, cwd = jar.parent, jar.parent.parent
    else:
        jar = REPO / "mindpalace-live.jar"
    if not jar.exists():
        # Version-proof glob: pom version moves (1.0.0 -> 1.1.0-beta1 -> ...)
        # made the hardcoded mindpalace-1.0.0.jar fallback dead (jar-swap
        # bug class cbb33ad).
        built = sorted(p for p in (REPO / "target").glob("mindpalace-*.jar")
                       if "original-" not in p.name and "-shaded" not in p.name)
        if built:
            jar = built[0]
    try:
        r = subprocess.run([JAVA, *JVM, "-jar", str(jar), "--selftest"],
                           capture_output=True, timeout=timeout, cwd=str(cwd))
    except subprocess.TimeoutExpired:
        r = None
    line = ""
    # Console can carry non-UTF8 glyphs (box-drawing from game banners) —
    # decode bytes with replacement instead of crashing the parse (found
    # in step 86: 0x97 inside the loading banner killed the whole check).
    blob = ((r.stdout or b"") + (r.stderr or b"")).decode("utf-8", errors="replace") if r else ""
    for l in blob.splitlines():
        if "RESULT" in l:
            line = l.strip()
    ok = bool(r) and r.returncode == 0 and "0 failed" in line
    out = {"ok": ok, "result": line, "returncode": r.returncode if r else None,
           "t": time.strftime("%Y-%m-%d %H:%M:%S")}
    (out_dir / "selftest_result.json").write_text(
        json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps(out, indent=2))
    return 0 if ok else 1


def stress(n):
    """H29: run the game's real --stress mode (rapid teleport/door/picker
    bursts on the game thread), capture the console to a file, and scan it
    for CME/exception signatures. Rounds are clamped by the engine (max 10)."""
    rounds = max(1, min(n, 10))
    console = REPO / "target" / f"stress-console.log"
    print(f"stress: launching {rounds} burst rounds (watching for exceptions)")
    try:
        # Frozen-jar preference (standing launch rule): run the live copy
        # when it exists; else resolve target/ by version-proof glob.
        stress_jar = REPO / "mindpalace-live.jar"
        if not stress_jar.exists():
            built = sorted(p for p in (REPO / "target").glob("mindpalace-*.jar")
                           if "original-" not in p.name and "-shaded" not in p.name)
            stress_jar = built[0] if built else stress_jar
        r = subprocess.run(
            [JAVA, *JVM, "-cp", str(stress_jar),
             "com.mindpalace.Main", "--demo", "--stress", str(rounds)],
            capture_output=True, timeout=300, cwd=str(REPO))
        blob = ((r.stdout or b"") + (r.stderr or b"")).decode("utf-8", errors="replace")
        console.write_text(blob, encoding="utf-8")
    except subprocess.TimeoutExpired:
        print("stress: TIMEOUT — possible freeze")
        return 1
    clean = "STRESS_RESULT: CLEAN" in blob
    bad = []
    for line in blob.splitlines():
        if ("ConcurrentModificationException" in line
                or "Exception in thread" in line
                or "[Stress] EXCEPTION" in line):
            bad.append(line.strip()[:120])
    verdict = clean and not bad
    print(f"stress: rounds={rounds} clean_flag={clean} exceptions={len(bad)}")
    for b in bad[:10]:
        print("  " + b)
    print("stress: CLEAN" if verdict else "stress: EXCEPTIONS FOUND")
    return 0 if verdict else 1


def steplog():
    """Step 86 (H265): post the latest selftest JSON to step-log issue #9.

    Reads target/selftest_result.json (written by --run-selftest), renders
    a compact evidence card, posts via gh. PAT from git credential manager
    (same self-sufficient path as scout_bot --steplog). Quota-free.
    """
    jf = REPO / "target" / "selftest_result.json"
    if not jf.exists():
        print("no selftest_result.json — run --run-selftest first")
        return 1
    d = json.loads(jf.read_text(encoding="utf-8"))
    verdict = "SELFTEST GREEN" if d.get("ok") else "SELFTEST FAILED"
    body = (f"H265 selftest evidence — {d.get('t', '?')}\n\n"
            f"- result: {d.get('result', '?')}\n"
            f"- returncode: {d.get('returncode', '?')}\n"
            f"- {verdict}\n\n"
            f"Source: target/selftest_result.json (test_bot --run-selftest, quota-free).")
    cmd = ["gh", "issue", "comment", "9", "-R", "chrisalunlloyd2-sudo/mindpalace", "--body", body]
    env = {**os.environ}
    if not env.get("GH_TOKEN") and not env.get("GITHUB_TOKEN"):
        try:
            r = subprocess.run(["git", "credential", "fill"],
                               input="protocol=https\nhost=github.com\n\n",
                               capture_output=True, text=True, timeout=30, cwd=str(REPO))
            for line in r.stdout.splitlines():
                if line.startswith("password="):
                    env["GH_TOKEN"] = line.split("=", 1)[1].strip()
                    break
        except Exception as e:
            print("credential lookup failed:", str(e)[:80])
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60, env=env)
        if r.returncode == 0:
            print("steplog posted:", r.stdout.strip()[-80:])
            return 0
        print("gh failed:", (r.stderr or r.stdout).strip()[:200])
        return 1
    except FileNotFoundError:
        print("gh not on PATH")
        return 1


if __name__ == "__main__":
    args = sys.argv[1:]
    if "--verify-shots" in args:
        sys.exit(verify_shots(args[args.index("--verify-shots") + 1]))
    elif "--run-selftest" in args:
        sys.exit(run_selftest(
            jar=args[args.index("--jar") + 1] if "--jar" in args else None,
            timeout=int(args[args.index("--timeout") + 1]) if "--timeout" in args else 120))
    elif "--steplog" in args:
        sys.exit(steplog())
    elif "--stress" in args:
        sys.exit(stress(int(args[args.index("--stress") + 1])))
    else:
        print(__doc__)
        sys.exit(1)