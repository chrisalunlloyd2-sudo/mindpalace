# Star view centering: baseline and acceptance (player perspective)

Revised 2026-12-30 (20:55 PST). This is the one page the after-fix capture is compared against, and the page the roster and hexflow graphic builds on: it needs a verified centered view to sit on. Baseline only: no view, camera or layout code is changed by this page.

## What is measured, and how

Everything is judged from the **player perspective**: the shipped first-person view as it appears in the running game window, never editor or layout coordinates.

- Offset = (centre of the block's ink) minus (centre of the viewport), in percent of the viewport width for x and of the height for y. **+x is right, +y is down.**
- Viewport = the client area of the game window, 1920 x 1055 in every capture here.
- A capture is a read-only, DPI-aware window capture. No input is sent to the game and the game is not restarted to obtain one.
- Ink = pixels whose brightest channel is above 60 (background is about 5 to 16). The client rectangle is derived from the window size (equal side and bottom borders, the title bar takes the rest).
- The model (draft PR #521) is a port of the shipped camera math. It reads its geometry from the Java source. It is a projection check, not a framebuffer capture.

## Views and offsets

### Title splash (player view, captured 2026-12-30 20:55 PST, no input sent)

![Title splash, player view](star_view/splash_player_view_2055.png)

The same frame with the viewport centre lines (green), the ink block (red) and the offset (yellow):

![Title splash with the offset drawn](star_view/splash_player_view_2055_annotated.png)

| | x | y |
| --- | --- | --- |
| **Standing offset** (recorded earlier today from the 13:18 capture) | **+9.48%** | **-3.22%** |
| Re-measured by a saved measuring program on this 20:55 frame | +9.48% (+182.0 px) | -3.18% (-33.5 px) |
| Same program on the 13:18 frame and on the first capture of the day (02:50) | +9.48% / +9.48% | -3.18% / -3.18% |

The ink block is identical in all three frames: client pixels (961, 409) to (1323, 579). The 0.04 point difference from the standing y value is the ink-threshold convention of the earlier hand reading; it is far below the 1% criterion and does not change the verdict. The cause is that the splash is left-anchored billboard text: all three lines share one left edge at the viewport centre, so the block sits right of and above centre.

### Night-sky star field (47 constellation stars)

**No player-perspective frame of the star field exists.** No capture so far has had it in view, and a frame needs a night view facing the constellation, which cannot be had without sending input to the game. The number below is a projection through the shipped camera math, not a framebuffer reading.

| | x | y |
| --- | --- | --- |
| **Standing offset** (projection) | **+3.56%** | **-0.37%** |

Cause: the star field is aimed at its layout origin, not at its own centre. What would fill the gap: one night-sky player view, facing the constellation anchor straight on, captured the same read-only way.

### Method proof: the #521 model

| | x | y |
| --- | --- | --- |
| Title splash, model | **0.00%** | **0.00%** |
| Star field, model | **0.00%** | **0.00%** |

18 checks in the draft PR #521, at four window sizes (1280x720, 1536x844, 1920x1055, 1024x768), each also run against a deliberately broken copy of the source to show that it fails when it should. Calibration of the model against the real frame: the live splash read +9.51% / -3.08% in the first hand reading, the model gave +9.40% / -2.44% on the same source. The model is not a capture and the fixed build has not been captured.

## Correction to the previous revision of this page

The previous revision said the running game was past its title splash and that a fresh capture would need input or a restart. That held for the earlier game instances. The current instance has been sitting on the splash since it was launched (waiting for a key), so the splash view above was taken with no input at all. The game is left on the splash: pressing a key would dismiss it, and the after-fix capture needs the fixed build anyway.

## Acceptance check for the fix

1. #521 is merged, the full build and the game self-check pass on it, and the game is restarted onto it through the restart request helper (one game at a time).
2. **Splash:** capture the title splash at launch with the same read-only, DPI-aware window capture at the same 1920 x 1055 client area, and measure the ink block of the three lines as above.
3. **Star field:** on a night frame (the world hour can be pinned for this), facing the constellation anchor straight on, capture and measure the block of the 47 stars.
4. Report each offset in percent of the viewport on both axes, next to the before numbers above.
5. **Pass: both |x| and |y| under 1% of the viewport, for both surfaces.** The pass bar recorded earlier today (from the Architect) was within 2% on both axes; a result between 1% and 2% meets that earlier bar and misses this target, and is reported as such with the numbers.
6. Any surface that misses is reported by name with its numbers; nothing is rounded to pass.

## Not proven

No in-game capture of the fixed build and no full build of #521 yet. The star field has no player-perspective frame at all. The shared billboard text routine still left-anchors other labels in the world (a follow-up that needs an in-game tour), so the centered view is not yet a verified baseline for the roster and hexflow graphic.
