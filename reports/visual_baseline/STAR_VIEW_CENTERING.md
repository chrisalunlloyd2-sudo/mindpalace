# Star view centering: baseline and acceptance (player perspective)

Written 2026-12-30. This is the one page the after-fix capture is compared against. It feeds the interactive roster and hexflow graphic, which needs a verified centered view to sit on.

## What is measured, and how

The view is judged from the **player perspective**: the shipped first-person view as it appears in the running game window, never editor or layout coordinates.

- Offset = (centre of the block's ink) minus (centre of the viewport), reported in percent of the viewport width for x and of the height for y. **+x is right, +y is down.**
- Viewport = the client area of the game window, 1920 x 1055 for the live captures.
- Live frames are read-only window captures (DPI-aware, so a scaled window is not cropped). No input is sent to the game to obtain them, and the running game is never restarted to obtain one.
- The model (draft PR #521) is a port of the shipped camera math. It reads the geometry from the Java source, so a source edit changes its numbers. It is a projection check, not a framebuffer capture.

## The numbers

| surface | before: measured offset (shipped player view) | #521 model, same measure | after-fix capture |
| --- | --- | --- | --- |
| Title splash, the three-line block | **+9.48% x, -3.22% y** (live capture, 13:18 PST on 2026-12-30). First reading the same morning: +9.51% x, -3.08% y | **0.00% x, 0.00% y** at 1280x720, 1536x844, 1920x1055 and 1024x768 | not taken yet |
| Night-sky star field, 47 constellation stars | **+3.56% x, -0.37% y**, aimed at its layout origin and projected through the shipped camera math. No live frame has had the star field in view, so this one is a projection, not a framebuffer reading | **0.00% x, 0.00% y** at the same four sizes | not taken yet |
| #521 model, summary | 18 checks pass; each is also run against a deliberately broken copy of the source and fails there | calibration: the live splash read +9.51% / -3.08%, the model gave +9.40% / -2.44% on the same source | - |

Causes found: the splash is left-anchored billboard text, so all three lines share one left edge at the viewport centre and the block sits right of and above centre; the star field is aimed at its layout origin, not at its own centre. Both are fixed at the view and layout level in #521, not by moving the underlying layout.

## Why there is no new capture in this page

The running game was relaunched several times on 2026-12-30, always on a build that predates #521, and it is past its title splash and not facing the star field. A fresh before-capture of either surface would need input sent to the game or a restart. Neither is done, so the standing numbers above are used.

## Acceptance check for the fix

1. #521 is merged, the full build and the game self-check pass on it, and the game is restarted onto it through the restart request helper (one game at a time).
2. **Splash:** capture the title splash at launch with the same read-only, DPI-aware window capture, at the same 1920 x 1055 client area. Measure the ink block of the three lines.
3. **Star field:** on a night frame (the world hour can be pinned for this), facing the constellation anchor straight on, capture and measure the block of the 47 stars.
4. Report each offset in percent of the viewport on both axes, in the table above, next to the before numbers.
5. **Pass: both |x| and |y| under 1% of the viewport, for both surfaces.** The pass bar recorded earlier (2026-12-30, from the Architect) was within 2% of the viewport on both axes; a result between 1% and 2% meets that earlier bar and misses this target, and is reported as such with the numbers.
6. Any surface that misses is reported by name with its numbers; nothing is rounded to pass.

## Not proven

No in-game capture of the fixed build, and no full build of #521 yet. The shared billboard text routine still left-anchors other labels in the world (a follow-up that needs an in-game tour), so the centered view is not yet a verified baseline for the roster and hexflow graphic.
