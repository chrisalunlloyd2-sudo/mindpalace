#!/usr/bin/env bash
# e2e.sh — the amazing test flow: build → selftest → E2E waypoint tour → verify.
# Usage: bash e2e.sh [shotdir]   (default: target/e2e-shots)
set -u
# REPO resolves from THIS script's location — main checkout for e2e.sh there,
# the worktree root for .worktrees/<id>/e2e.sh (the hardcoded checkout path
# made the worktree copy build+verify the wrong tree).
E2E_SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cygpath -m "$E2E_SCRIPT_DIR" 2>/dev/null || echo "$E2E_SCRIPT_DIR")"
JAVA_HOME="C:/Program Files/Java/jdk-17"
MVN="C:\\ProgramData\\chocolatey\\lib\\maven\\apache-maven-3.9.16\\bin\\mvn.cmd"
DIR="${1:-$REPO/target/e2e-shots}"
# Normalize ONCE to a mixed Windows path (C:/..., forward slashes): java.exe
# and Windows Python both resolve a literal "/c/..." as "C:\c\..." (current-
# drive-relative), so the tour used to write shots into a C:\c\ shadow dir that
# the rm -rf below never cleaned — stale shots from older runs could then
# satisfy the verify step. The mixed form works for bash tools (rm/mkdir),
# java.exe, and Windows Python alike, so writer and reader share one dir.
DIR=$(cygpath -m "$DIR" 2>/dev/null || echo "$DIR")
cd "$REPO"

echo "=== [1/4] BUILD ==="
export JAVA_HOME
MSYS_NO_PATHCONV=1 cmd.exe /c "$MVN -DskipTests package" 2>&1 | grep -E "BUILD SUCCESS|BUILD FAILURE|ERROR" | tail -3
grep -q "BUILD FAILURE" /dev/null 2>/dev/null; # noop
# Resolve by glob: pom version changes (1.0.0 -> 1.1.0-beta1) broke the hardcoded name.
BUILD_JAR=$(ls target/mindpalace-*.jar 2>/dev/null | grep -vE "original-|-shaded" | head -1)
[ -n "$BUILD_JAR" ] || { echo "e2e: no built jar in target/"; exit 1; }

echo "=== [2/4] SELFTEST ==="
# 420s cap: the selftest suite grew past 2m (53→54 checks; the sync script
# got the same raise 2026-09-27 after a cap-110 run silently truncated it).
# t_0c1374b0: 110/120s starved this box — world build alone runs ~5min on the
# Intel HD 510 (73 rooms × Files.isRegularFile). 400s selftest observed green;
# tour = world build + 17 waypoints × 6s + margin. 700s: tonight's box hit
# 400s with the selftest STILL in world build (LiveUpdate rooms) — same
# budget as the tour, since it is the same work.
# t_ffb1dd32 (2026-10-16): with the 22-waypoint tour budget at 1200, the
# selftest phase hit timeout 700 mid-suite (27 PASS lines, no RESULT, killed
# at ~10:47 while the world was still cycling) — same box, same contention.
# Raised to the same 1200 so both phases cap at identical budgets.
timeout 1200 "$JAVA_HOME/bin/java" -Dprism.order=sw -Dprism.vsync=false \
  -XX:+UseG1GC -XX:MaxGCPauseMillis=200 -Xms256m -Xmx768m \
  -jar "$BUILD_JAR" --selftest > /tmp/e2e_selftest.log 2>&1
grep -a "RESULT" /tmp/e2e_selftest.log | tail -1

echo "=== [3/4] E2E WAYPOINT TOUR ==="
rm -rf "$DIR"; mkdir -p "$DIR"
# STEP 94v7: --time 21 pins the whole world to NIGHT (sky phase 2, lake +
# fountain purple drift, moon up, stars) so v7's night features are exercised
# regardless of the real wall clock. Day shot 12_nash_fountain keeps its
# bright-sky look via the day branch — fnight uses the same TimeClock now.
# t_0c1374b0: 700s budget — world build alone runs ~5min on the Intel HD 510.
# t_ffb1dd32 (2026-10-16): waypoint list grew 17→22 (labels at line ~66) while
# the budget stayed 700 — tour was SIGTERM-killed after waypoint 07 with the
# world live and no crash in the log. World build ~5-8min + 22 waypoints ×
# (6s framing + FPS eval at 3-13 fps on this box) needs ~1200s. Same raise
# precedent as 420→700 above.
# #255: the MP-004 worst-frame gate (GameEngine [PERF_OK/FAIL]) was built but
# e2e.sh never armed it. Thresholds from the box's own baselines: quiet runs
# peak at 54ms/waypoint (2026-10-07_final_quiet: n=21, max 54.2ms); a
# co-resident live-game tour shows 0.5-1.2s stalls at ~half the waypoints but
# still averages 39fps. So: limit 500ms, N=20 of 34 — fails ONLY when the
# whole tour is contended/regressed, tolerates a few genuine spikes; still
# only warns on a software rasteriser (engine-side).
# t_3d7b6095 (2026-11-19): 1200s was SIGTERM-killed before the first shot even
# landed under live-game contention (4.9s startup frame, 17 fps; the box was
# running mindpalace-live.jar + a sibling worktree build). The standing MP
# gate says budgets can't fix co-residency — only more headroom: raise the
# TOUR budget to 2400 (selftest phase stays at its 1200, already green).
timeout 2400 "$JAVA_HOME/bin/java" -Dprism.order=sw -Dprism.vsync=false \
  -Dmindpalace.e2e.maxFrameMs=500 -Dmindpalace.e2e.maxOverWaypoints=20 \
  -XX:+UseG1GC -XX:MaxGCPauseMillis=200 -Xms256m -Xmx768m \
  -jar "$BUILD_JAR" --e2e "$DIR" --time 21 > /tmp/e2e_tour.log 2>&1
grep -aE "\[E2E\]|\[E2E-SHOT\]|\[E2E-HUD-GATE\] SUMMARY" /tmp/e2e_tour.log
# t_0c1374b0: the HUD-gate verify below reads the tour log via Windows python,
# which cannot resolve MSYS /tmp — mirror it into target/ (cwd = $REPO).
cp -a /tmp/e2e_tour.log target/e2e_tour.log 2>/dev/null || true

echo "=== [4/4] VERIFY SHOTS (exist + non-black) ==="
python - "$DIR" <<'PYEOF'
import sys, os, struct, zlib
d = sys.argv[1]
# Kept in lockstep with GameEngine e2e waypoint labels (captureLabeled calls,
# ~line 4946): when the tour gains/renames a waypoint, update this list too —
# a stale list here false-fails the gate on shots that were actually captured.
labels = ["01_spawn_view","02_rotor_rings","03_turing_tape","04_banburismus_gauge","05_main_hall",
          "06_room_doorway","07_todo_crystals","08_hall_lookback","09_agents","10_portal_pad",
          "11_floor2_picker","12_nash_fountain","13_door_prompt","14_plugboard",
          "15_forest_path","16_room_interior","17_hall_windows","18_poster_wall",
          "19_gist_wall","20_sky","21_water","22_mansion_spawn",
          "23_options_main","24_options_video","25_options_controls","26_options_audio",
          "27_options_music","28_options_agents","29_options_evolution","30_options_theme",
          "31_door_mid_dissolve","32_door_portal_open","33_door_swirl",
          "34_gist_wall_p2","35_bloom_showcase","36_einstein_campus","37_lab_hall_interior"]
fail = 0
def load_png(path):
    with open(path, "rb") as f:
        data = f.read()
    w, h = struct.unpack(">II", data[16:24])
    idat = b""
    i = 8
    while i < len(data):
        ln = struct.unpack(">I", data[i:i+4])[0]
        typ = data[i+4:i+8]
        if typ == b"IDAT": idat += data[i+8:i+8+ln]
        i += 12 + ln
    raw = zlib.decompress(idat)
    stride = 1 + w * 4  # RGBA8 output of LWJGL Screenshot
    return w, h, raw, stride
def px_at(raw, stride, x, y):
    o = y * stride + 1 + x * 4
    return raw[o], raw[o+1], raw[o+2]
for lbl in labels:
    files = [f for f in os.listdir(d) if f.startswith(lbl)] if os.path.isdir(d) else []
    if not files:
        print(f"MISSING {lbl}"); fail += 1; continue
    w, h, raw, stride = load_png(os.path.join(d, files[0]))
    n = 0; total = 0
    # Full-frame sample (every 8th px, every 4th row) — the old top-40-rows
    # sample read the dark hallway ceiling/sky and flagged every shot
    # TOO-DARK (mean 0.3–2.3) even while features rendered fine.
    for row in range(0, h, 4):
        base = row * stride + 1
        for x in range(0, w, 8):
            o = base + x * 4
            if o + 2 < len(raw):
                total += raw[o] + raw[o+1] + raw[o+2]
                n += 2
    mean = total / max(n, 1)
    # Black-frame detector: a dead-GPU/failed render is ~0.0; the dimmest real
    # interior shot (07_todo_crystals) measures ~1.5 full-frame. 1.0 splits
    # them with margin. (The old 6.0 was calibrated for top-rows sampling of
    # bright scenes and flagged every dim hallway shot.)
    status = "OK" if mean > 1.0 else "TOO-DARK"
    if mean <= 1.0: fail += 1
    print(f"{lbl}: {files[0]} {w}x{h} brightness={mean:.1f} {status}")

# Portal color-pair hue assertion — floor 0's pad (Amber/Cerulean pair) must
# show BOTH hue families in the 10_portal_pad shot: the amber ring (warm,
# r-dominant) and the cerulean beam/pad (cool, b-dominant). Sampled in the
# middle band of the center third — the camera sits 6m from the pad aiming
# 12° down, so the ring lands bottom-center and the beam fills the middle.
# The cerulean window is relaxed on green (bloom blows the beam core toward
# white, leaving b-dominant fringes) but keeps b>r+40 so pure-blue noise
# (crystal glow) doesn't count.
portal = [f for f in os.listdir(d) if f.startswith("10_portal_pad")] if os.path.isdir(d) else []
if not portal:
    print("MISSING 10_portal_pad hue check"); fail += 1
else:
    w, h, raw, stride = load_png(os.path.join(d, portal[0]))
    amber = cerulean = 0
    for y in range(int(h*0.25), int(h*0.8), 2):
        for x in range(w//3, 2*w//3, 2):
            r, g, b = px_at(raw, stride, x, y)
            if r > 120 and r > g + 30 and r > b + 50: amber += 1        # warm ring
            if b > 120 and b > r + 40 and g > 50: cerulean += 1         # cool beam
    ok = amber > 100 and cerulean > 100
    print(f"portal color pair: amber={amber} cerulean={cerulean} "
          + ("OK" if ok else "HUE-FAIL"))
    if not ok: fail += 1

# Unified interaction prompt hue assertion (TASK 0002) — the 13_door_prompt
# shot stands 1.5m from a repo door facing it, so the magenta prompt
# ("[ENTER] Open door: ...") must render HUD-anchored above view center.
# Prompt color = (1.0, 0.2, 0.9) — the ONLY magenta HUD text (wallet is gold,
# room info cyan, hotkeys grey), so b and r both high with g low is a clean
# signature. Sample the middle band; require >40 hits (a text line at
# 1920x1080 with 0.065 char size yields hundreds; control shots have ~0).
prompt = [f for f in os.listdir(d) if f.startswith("13_door_prompt")] if os.path.isdir(d) else []
if not prompt:
    print("MISSING 13_door_prompt hue check"); fail += 1
else:
    w, h, raw, stride = load_png(os.path.join(d, prompt[0]))
    magenta = 0
    for y in range(int(h*0.35), int(h*0.60), 1):
        for x in range(w//4, 3*w//4, 2):
            r, g, b = px_at(raw, stride, x, y)
            if r > 140 and b > 120 and g < 90 and r > g + 70 and b > g + 50: magenta += 1
    ok = magenta > 40
    print(f"door prompt magenta text: {magenta} " + ("OK" if ok else "HUE-FAIL"))
    if not ok: fail += 1

# t_0c1374b0 HUD-slots overlap gate — the tour projects every primary slot's
# gate rect through the REAL camera at each waypoint framing and logs
# [E2E-HUD-GATE] lines: OVERLAP (two visible primaries intersect on screen)
# or OFFFRAME (a slot's anchor left the frustum). The same counter drives the
# tour's own exit code; this grep is the verify-side double-check.
hud_fail = 0
try:
    tour = open("target/e2e_tour.log", "r", errors="replace").read()
    hud_fail += tour.count("[E2E-HUD-GATE] OVERLAP")
    hud_fail += tour.count("=OFFFRAME(")
    hud_fail += tour.count("HUD gate FAILED")
    if hud_fail:
        print(f"HUD slot gate: {hud_fail} OVERLAP/OFFFRAME/FAILED line(s) — FAIL")
    else:
        print("HUD slot gate: 0 overlaps, all slots in-frame OK")
except FileNotFoundError:
    print("HUD slot gate: tour log missing — FAIL")
    hud_fail += 1
fail += hud_fail
# #255: MP-004 worst-frame gate double-check — same pattern as the HUD gate
# (the tour's own exit code 2 also encodes a PERF_FAIL; the script never reads
# the java exit status, so this grep is the verify-side enforcement).
perf_fail = 0
try:
    tour = open("target/e2e_tour.log", "r", errors="replace").read()
    perf_fail += tour.count("[PERF_FAIL]")
    if perf_fail:
        print(f"PERF gate: {perf_fail} [PERF_FAIL] line(s) — FAIL")
    else:
        print("PERF gate: no [PERF_FAIL] — OK" if "[PERF_" in tour else "PERF gate: not armed in this run (no -Dmindpalace.e2e.maxFrameMs) — OK")
except FileNotFoundError:
    print("PERF gate: tour log missing — FAIL")
    perf_fail += 1
fail += perf_fail
print("VERIFY-PASS" if fail == 0 else f"VERIFY-FAIL ({fail})")
sys.exit(0 if fail == 0 else 1)
PYEOF