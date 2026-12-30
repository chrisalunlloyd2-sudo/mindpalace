#!/usr/bin/env python3
"""Player-view projection: where things land on the PLAYER's screen, measured in pixels and percent of the viewport.

The game cannot be driven from a script while the live game runs (one game at a time), so this ports the shipped first-person
camera (render/Camera.java: yaw 0 looks +Z, vertical field of view, JOML perspective and lookAt) and reads the geometry it projects
straight out of the Java source, so an edit to the source changes the numbers:

  * the night-sky star field  (world/Constellation.java patterns and anchors; the call site in world/WorldBuilder.java)
  * the title splash          (ui/SplashScreen.java three billboard lines; render/FontRenderer.java billboard glyph layout)

Pure standard library plus numpy-free math; PNG output needs Pillow and is optional.

  python scripts/player_view_projection.py [--root DIR] [--size 1536x844] [--png OUT_PREFIX]

Calibration (2026-12-30, before the fix): a DPI-aware capture of the live title splash (1920x1055 client) measured the ink block at
+9.51% of width and -3.08% of height from the viewport centre; this model, on the same source, gave +9.40% and -2.44% (ink is
smaller than the glyph quads the model boxes, which accounts for the vertical difference). All three lines shared one left edge at
the viewport centre in the real frame, which is the left-anchored billboard layout this port evaluates.

Offsets are reported as (block centre - viewport centre): +x is right, +y is DOWN (screen convention), in px and in percent of the
viewport width / height.
"""
import argparse
import math
import re
import sys
from pathlib import Path

NEAR_DEFAULT = 0.1


# ------------------------------------------------------------------ source readers
def _read(root, rel):
    return (Path(root) / rel).read_text(encoding="utf-8", errors="replace")


def jf(token):
    """Java float literal -> float."""
    return float(token.rstrip("fF"))


def read_camera(root):
    src = _read(root, "src/main/java/com/mindpalace/render/Camera.java")
    fov = jf(re.search(r"private float fov\s*=\s*([-\d.]+f?)", src).group(1))
    m = re.search(r"private float near\s*=\s*([-\d.]+f?),\s*far\s*=\s*([-\d.]+f?)", src)
    return {"fov": fov, "near": jf(m.group(1)), "far": jf(m.group(2))}


def read_constellation(root):
    src = _read(root, "src/main/java/com/mindpalace/world/Constellation.java")
    pats = []
    for m in re.finditer(r'new Pattern\("([^"]+)",\s*([\d.]+)f,\s*new Star\[\]\{(.*?)\},\s*new int', src, re.S):
        stars = [(jf(a), jf(b)) for a, b, _ in
                 re.findall(r"new Star\((-?[\d.]+f?),\s*(-?[\d.]+f?),\s*([\d.]+f?)\)", m.group(3))]
        pats.append({"name": m.group(1), "scale": jf(m.group(2)), "stars": stars})
    am = re.search(r"ANCHORS\s*=\s*\{(.*?)\};", src, re.S)
    anchors = [(jf(a), jf(b)) for a, b in re.findall(r"\{\s*(-?[\d.]+f?),\s*(-?[\d.]+f?)\s*\}", am.group(1))]
    half = jf(re.search(r"float half\s*=\s*([\d.]+f?)\s*\*\s*pat\.scale", src).group(1))
    back = re.search(r"float backZ\s*=\s*camZ\s*-\s*(?:SKY_DISTANCE|([\d.]+f?))", src)
    back_z = jf(back.group(1)) if back.group(1) else jf(re.search(r"SKY_DISTANCE\s*=\s*([\d.]+f?)", src).group(1))
    star_z = jf(re.search(r"pts\[i\]\s*=\s*new Vector3f\(.*?backZ\s*\+\s*([\d.]+f?)\)", src).group(1))
    # the layout recentre, if the source has one: added to every star, metres on the sky plane
    sh = re.search(r"LAYOUT_SHIFT_X\s*=\s*(-?[\d.]+f?),\s*LAYOUT_SHIFT_Y\s*=\s*(-?[\d.]+f?)", src)
    shift = (jf(sh.group(1)), jf(sh.group(2))) if sh else (0.0, 0.0)
    if sh and "a[0] + LAYOUT_SHIFT_X" not in src:
        raise ValueError("LAYOUT_SHIFT is declared but not applied to the star x position")
    return {"patterns": pats, "anchors": anchors, "half": half, "back": back_z, "star_z": star_z, "shift": shift}


def read_sky_raise(root):
    """The call site's vertical offset of the layout origin above the camera (the 26f in camPos.y + 26f)."""
    src = _read(root, "src/main/java/com/mindpalace/world/WorldBuilder.java")
    return jf(re.search(r"Constellation\.render\(r,\s*camPos\.x,\s*camPos\.y\s*\+\s*([\d.]+f?),", src).group(1))


def layout_points(c):
    """Every constellation star as (x, y) metres from the layout origin (anchor + pattern offset)."""
    pts = []
    for p, (ax, ay) in zip(c["patterns"], c["anchors"]):
        h = c["half"] * p["scale"]
        for sx, sy in p["stars"]:
            pts.append((ax + sx * h + c["shift"][0], ay + sy * h + c["shift"][1]))
    return pts


def layout_bbox_center(c):
    pts = layout_points(c)
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return ((min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0)


# ------------------------------------------------------------------ camera port
def basis(yaw_deg, pitch_deg):
    yr, pr = math.radians(yaw_deg), math.radians(pitch_deg)
    front = (math.sin(yr) * math.cos(pr), math.sin(pr), math.cos(yr) * math.cos(pr))
    n = math.sqrt(sum(v * v for v in front))
    front = tuple(v / n for v in front)
    # right = normalize(front x worldUp)
    right = (front[1] * 0 - front[2] * 1, front[2] * 0 - front[0] * 0, front[0] * 1 - front[1] * 0)
    rn = math.sqrt(sum(v * v for v in right))
    right = tuple(v / rn for v in right)
    # up = normalize(right x front)
    up = (right[1] * front[2] - right[2] * front[1], right[2] * front[0] - right[0] * front[2], right[0] * front[1] - right[1] * front[0])
    un = math.sqrt(sum(v * v for v in up))
    up = tuple(v / un for v in up)
    return front, right, up


def aim_angles(src_pt, dst_pt):
    """yaw, pitch (degrees) that look from src_pt at dst_pt, as the engine's own tour does (atan2(x, z), asin(y))."""
    d = tuple(b - a for a, b in zip(src_pt, dst_pt))
    n = math.sqrt(sum(v * v for v in d))
    d = tuple(v / n for v in d)
    return math.degrees(math.atan2(d[0], d[2])), math.degrees(math.asin(max(-1.0, min(1.0, d[1]))))


def project(pt, cam_pos, yaw, pitch, fov_deg, width, height, near=NEAR_DEFAULT, far=200.0):
    """-> (px, py, depth) in screen pixels (origin top-left, y down), or None when behind the near plane / past the far plane."""
    front, right, up = basis(yaw, pitch)
    d = tuple(p - c for p, c in zip(pt, cam_pos))
    zc = sum(a * b for a, b in zip(d, front))
    if zc < near or zc > far:
        return None
    xc = sum(a * b for a, b in zip(d, right))
    yc = sum(a * b for a, b in zip(d, up))
    f = 1.0 / math.tan(math.radians(fov_deg) / 2.0)
    ndc_x = (f / (width / float(height))) * xc / zc
    ndc_y = f * yc / zc
    return ((ndc_x + 1.0) / 2.0 * width, (1.0 - ndc_y) / 2.0 * height, zc)


def offsets(points_px, width, height):
    """Bounding-box centre of the projected points relative to the viewport centre: dict of px and % (y down)."""
    xs = [p[0] for p in points_px]
    ys = [p[1] for p in points_px]
    bx, by = (min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0
    dx, dy = bx - width / 2.0, by - height / 2.0
    return {"dx_px": dx, "dy_px": dy, "dx_pct": 100.0 * dx / width, "dy_pct": 100.0 * dy / height,
            "bbox": (min(xs), min(ys), max(xs), max(ys))}


# ------------------------------------------------------------------ star field
def star_world_points(root, cam_pos):
    c = read_constellation(root)
    raise_y = read_sky_raise(root)
    ox, oy, oz = cam_pos[0], cam_pos[1] + raise_y, cam_pos[2] - c["back"]
    pts = [(ox + x, oy + y, oz + c["star_z"]) for x, y in layout_points(c)]
    origin = (ox, oy, oz)
    return c, pts, origin


def star_view(root, size, cam_pos=(0.0, 1.6, 0.0), aim="origin", pitch_override=None, yaw_override=None):
    """Project the constellation stars for a player at cam_pos.

    aim = 'origin': look straight at the layout origin the engine places the field around (the natural way to face it)
          'pose'  : use yaw_override / pitch_override as given
    """
    W, H = size
    cam = read_camera(root)
    c, pts, origin = star_world_points(root, cam_pos)
    if aim == "origin":
        yaw, pitch = aim_angles(cam_pos, (origin[0], origin[1], origin[2] + c["star_z"]))
    else:
        yaw, pitch = yaw_override, pitch_override
    shown = []
    for p in pts:
        q = project(p, cam_pos, yaw, pitch, cam["fov"], W, H, cam["near"], cam["far"])
        if q is not None:
            shown.append(q)
    inside = [q for q in shown if 0 <= q[0] <= W and 0 <= q[1] <= H]
    res = {"aim": aim, "yaw": yaw, "pitch": pitch, "stars": len(pts), "in_front": len(shown), "in_view": len(inside),
           "origin": origin, "fov": cam["fov"], "shift": c["shift"], "true_center": layout_bbox_center(c)}
    if shown:
        res["offset"] = offsets(shown, W, H)
    res["screen"] = shown
    return res


# ------------------------------------------------------------------ splash (title screen)
def read_splash(root):
    src = _read(root, "src/main/java/com/mindpalace/ui/SplashScreen.java")
    dist = jf(re.search(r"front\)\.mul\(\s*([\d.]+f?)\s*\)", src).group(1))
    lines = []
    for m in re.finditer(r'centered\(font,\s*"([^"]*)",\s*anchor,\s*right,\s*up,\s*(-?[\d.]+f?),\s*([\d.]+f?),', src):
        text, upo, size = m.group(1), jf(m.group(2)), jf(m.group(3))
        helper = re.search(r"private static void centered\(.*?\n\s*Vector3f at = (.*?);", src, re.S).group(1)
        sub = re.search(r"\.sub\(new Vector3f\(right\)\.mul\(([^;]*?)\)\)\s*$", helper)
        shift = 0.0
        if sub:
            shift = -eval(sub.group(1).replace("text.length()", str(len(text))).replace("size", repr(size)).replace("2f", "2.0"),
                          {"__builtins__": {}}, {})
        lines.append({"mode": "Billboard", "text": text, "size": size, "up": upo, "right": shift})
    for m in re.finditer(r'font\.render(Billboard\w*)\(\s*"([^"]*)",\s*new Vector3f\(anchor\)([^;]*?),\s*([\d.]+f?),\s*new Vector3f', src, re.S):
        mode, text, adj, size = m.group(1), m.group(2), m.group(3), jf(m.group(4))
        up = 0.0
        for sign, val in re.findall(r"\.(add|sub)\(new Vector3f\(up\)\.mul\(\s*(-?[\d.]+f?)\s*\)\)", adj):
            up += jf(val) * (1.0 if sign == "add" else -1.0)
        right = 0.0
        for sign, val in re.findall(r"\.(add|sub)\(new Vector3f\(right\)\.mul\(([^)]*)\)\)", adj):
            expr = val.replace("f", "")
            right += eval(expr, {"__builtins__": {}}, {"n": len(text), "size": size}) * (1.0 if sign == "add" else -1.0)
        lines.append({"mode": mode, "text": text, "size": size, "up": up, "right": right})
    return {"distance": dist, "lines": lines}


def read_billboard_offset(root):
    """The per-glyph advance expression of FontRenderer's cylindrical-billboard branch, as a python callable (i, charSize, totalW) -> offset
    along screen-right of glyph i's ORIGIN (the glyph quad spans [0, 1] x charSize from its origin)."""
    src = _read(root, "src/main/java/com/mindpalace/render/FontRenderer.java")
    m = re.search(r"float bx\s*=\s*position\.x\s*\+\s*cameraRight\.x\s*\*\s*\((.*?)\);", src)
    expr = m.group(1).replace("f", "").replace("2.0", "2.0")
    expr = re.sub(r"(\d)\s*f\b", r"\1", expr)
    return expr


def splash_view(root, size):
    """Project the title splash's three lines. Each glyph is a quad of charSize x 1.6*charSize whose origin is its lower-left corner."""
    W, H = size
    cam = read_camera(root)
    sp = read_splash(root)
    expr = read_billboard_offset(root)
    f = 1.0 / math.tan(math.radians(cam["fov"]) / 2.0)
    px_per_unit_y = (H / 2.0) * f / sp["distance"]          # at the anchor's depth, one world unit is this many pixels (both axes: square pixels)
    corners = []
    per_line = []
    for ln in sp["lines"]:
        n, cs = len(ln["text"]), ln["size"]
        total = n * cs
        offs = []
        for i in range(n):
            if ln["mode"] == "Billboard":
                offs.append(eval(expr, {"__builtins__": {}}, {"i": i, "charSize": cs, "totalW": total}))
            else:  # renderBillboardLeft: anchor is the left edge
                offs.append(i * cs)
        x0 = min(offs) + ln["right"]
        x1 = max(offs) + cs + ln["right"]
        y0, y1 = ln["up"], ln["up"] + 1.6 * cs
        per_line.append({"text": ln["text"], "x0": x0, "x1": x1, "y0": y0, "y1": y1})
        for (ux, uy) in ((x0, y0), (x1, y0), (x0, y1), (x1, y1)):
            corners.append((W / 2.0 + ux * px_per_unit_y, H / 2.0 - uy * px_per_unit_y))
    off = offsets(corners, W, H)
    lines_px = []
    for pl in per_line:
        lines_px.append({"text": pl["text"], "left_px": W / 2.0 + pl["x0"] * px_per_unit_y, "right_px": W / 2.0 + pl["x1"] * px_per_unit_y,
                         "centre_x_pct": 100.0 * ((W / 2.0 + (pl["x0"] + pl["x1"]) / 2.0 * px_per_unit_y) - W / 2.0) / W})
    return {"offset": off, "lines": lines_px, "px_per_unit": px_per_unit_y, "distance": sp["distance"], "corners": corners, "billboard_expr": expr}


# ------------------------------------------------------------------ png
def write_star_png(res, size, path, title):
    from PIL import Image, ImageDraw
    W, H = size
    im = Image.new("RGB", (W, H), (5, 5, 13))
    d = ImageDraw.Draw(im)
    for (x, y, _z) in res["screen"]:
        d.ellipse((x - 3, y - 3, x + 3, y + 3), fill=(217, 224, 255))
    cx, cy = W / 2.0, H / 2.0
    d.line((cx - 20, cy, cx + 20, cy), fill=(0, 255, 136))
    d.line((cx, cy - 20, cx, cy + 20), fill=(0, 255, 136))
    off = res.get("offset")
    if off:
        x0, y0, x1, y1 = off["bbox"]
        d.rectangle((x0, y0, x1, y1), outline=(255, 170, 0))
        d.line((cx, cy, (x0 + x1) / 2, (y0 + y1) / 2), fill=(255, 51, 102))
        txt = "%s | yaw %.1f pitch %.1f | offset %+.0f px (%+.2f%%) x, %+.0f px (%+.2f%%) y | %d of %d stars in view" % (
            title, res["yaw"], res["pitch"], off["dx_px"], off["dx_pct"], off["dy_px"], off["dy_pct"], res["in_view"], res["stars"])
    else:
        txt = "%s | yaw %.1f pitch %.1f | no star in front of the camera" % (title, res["yaw"], res["pitch"])
    d.text((12, 12), txt, fill=(200, 200, 200))
    im.save(path)


def write_splash_png(sv, size, path, title):
    from PIL import Image, ImageDraw
    W, H = size
    im = Image.new("RGB", (W, H), (5, 5, 13))
    d = ImageDraw.Draw(im)
    cx, cy = W / 2.0, H / 2.0
    d.line((cx - 20, cy, cx + 20, cy), fill=(0, 255, 136))
    d.line((cx, cy - 20, cx, cy + 20), fill=(0, 255, 136))
    xs = [c[0] for c in sv["corners"]]
    ys = [c[1] for c in sv["corners"]]
    for k in range(0, len(sv["corners"]), 4):
        quad = sv["corners"][k:k + 4]
        qx = [c[0] for c in quad]
        qy = [c[1] for c in quad]
        d.rectangle((min(qx), min(qy), max(qx), max(qy)), outline=(255, 214, 89), fill=(60, 52, 22))
    d.rectangle((min(xs), min(ys), max(xs), max(ys)), outline=(255, 170, 0))
    off = sv["offset"]
    d.line((cx, cy, (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2), fill=(255, 51, 102))
    d.text((12, 12), "%s | block centre offset %+.0f px (%+.2f%%) x, %+.0f px (%+.2f%%) y" % (
        title, off["dx_px"], off["dx_pct"], off["dy_px"], off["dy_pct"]), fill=(200, 200, 200))
    im.save(path)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(Path(__file__).resolve().parent.parent))
    ap.add_argument("--size", default="1536x844")
    ap.add_argument("--png", default=None, help="write PREFIX_stars.png and PREFIX_splash.png")
    ap.add_argument("--label", default="shipped")
    a = ap.parse_args(argv)
    W, H = (int(v) for v in a.size.split("x"))
    sv = splash_view(a.root, (W, H))
    o = sv["offset"]
    print("SPLASH  viewport %dx%d  block centre offset: x %+.1f px (%+.2f%% of width)  y %+.1f px (%+.2f%% of height)   [+y is down]" % (
        W, H, o["dx_px"], o["dx_pct"], o["dy_px"], o["dy_pct"]))
    for ln in sv["lines"]:
        print("   line %-30r left %.0f px  right %.0f px  centre %+.2f%% of width" % (ln["text"], ln["left_px"], ln["right_px"], ln["centre_x_pct"]))
    out = {}
    for name, kw in (("spawn (yaw 0, pitch 0: looks +Z)", dict(aim="pose", yaw_override=0.0, pitch_override=0.0)),
                     ("facing the field (yaw 180, pitch 0)", dict(aim="pose", yaw_override=180.0, pitch_override=0.0)),
                     ("aimed straight at the field origin", dict(aim="origin"))):
        r = star_view(a.root, (W, H), **kw)
        out[name] = r
        if "offset" in r:
            so = r["offset"]
            print("STARS   %-40s in view %2d/%d  bbox-centre offset: x %+.1f px (%+.2f%%)  y %+.1f px (%+.2f%%)  aim=%s yaw %.1f pitch %.1f" % (
                name, r["in_view"], r["stars"], so["dx_px"], so["dx_pct"], so["dy_px"], so["dy_pct"], r["aim"], r["yaw"], r["pitch"]))
        else:
            print("STARS   %-40s none in front of the camera" % name)
    if a.png:
        write_splash_png(sv, (W, H), a.png + "_splash.png", a.label + " splash")
        write_star_png(out["aimed straight at the field origin"], (W, H), a.png + "_stars.png", a.label + " stars (aimed)")
        write_star_png(out["facing the field (yaw 180, pitch 0)"], (W, H), a.png + "_stars_facing.png", a.label + " stars (facing, pitch 0)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
