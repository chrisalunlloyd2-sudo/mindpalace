package com.mindpalace.ui;

import com.mindpalace.render.Camera;
import com.mindpalace.render.FontRenderer;
import org.joml.Matrix4f;
import org.joml.Vector3f;
import org.lwjgl.opengl.GL11;

/**
 * #304: intro splash — game title + "press any key" before the world view.
 *
 * <p>Pure state plus the existing billboard text path (no new rendering
 * infrastructure — AGENTS.md hard rule #5, cheap adds only). Gated OFF for
 * {@code --demo}/{@code --selftest} so automated boots and the E2E waypoint
 * tour never block on it; dismissed by any input activity (key, click, mouse
 * move) via {@code Input.consumeActivity()}.</p>
 */
public final class SplashScreen {

    private boolean visible;

    /** Hidden under demo/selftest so automated boots go straight to gameplay. */
    public static boolean shouldShow(boolean demoMode, boolean selfTest) {
        return !demoMode && !selfTest;
    }

    /** Hidden whenever the E2E tour / autodrive drives the game: an unattended
     *  tour never presses a key, the splash stays up, render() early-returns
     *  and the pending waypoint shot never flushes — the tour wedges at
     *  waypoint 1 forever (found live: run-2 of the poster e2e, 30 min idle;
     *  re-found 2026-12-19, three dark-window tours died at the same gate). */
    public void hideForAutomation() {
        visible = false;
    }

    public void show() { visible = true; }

    public boolean isVisible() { return visible; }

    /** Any input dismisses; false when already gone. */
    public boolean dismiss() {
        if (!visible) return false;
        visible = false;
        return true;
    }

    /** Dark wash + title block + prompt, billboarded in front of the camera. */
    public void render(FontRenderer font, Camera cam, int width, int height) {
        if (!visible || font == null || cam == null) return;
        GL11.glClearColor(0.02f, 0.02f, 0.05f, 1f);
        GL11.glClear(GL11.GL_COLOR_BUFFER_BIT);

        Matrix4f proj = cam.getProjectionMatrix((float) width / height);
        Matrix4f view = cam.getViewMatrix();
        Vector3f camPos = cam.getPosition();
        Vector3f front = cam.getFront();
        Vector3f up = cam.getUp();
        Vector3f anchor = new Vector3f(camPos).add(new Vector3f(front).mul(2.4f));
        Vector3f right = cam.getRight();

        // The anchor is the screen centre. Each line is centred on it across, and the three-line block is centred on it
        // up and down (glyph quads are 1.6 x the char size tall and rise from their origin): offsets solved with
        // scripts/player_view_projection.py, held to 2% of the viewport by scripts/test_player_view_centering.py.
        centered(font, "MINDPALACE", anchor, right, up, 0.118f, 0.115f, new Vector3f(1f, 0.84f, 0.35f), proj, view, camPos);
        centered(font, "your repositories, as rooms", anchor, right, up, -0.132f, 0.042f, new Vector3f(0.75f, 0.78f, 0.85f), proj, view, camPos);
        centered(font, "PRESS ANY KEY", anchor, right, up, -0.302f, 0.055f, new Vector3f(1f, 1f, 1f), proj, view, camPos);
    }

    /** One billboard line centred across the anchor. renderBillboard places glyph i at position + right * (i * size), so a
     *  string starts AT its position and runs right (its own comment says it centres; the code does not). Starting half the
     *  string's width to the left centres it. If renderBillboard is ever made to centre, delete this shift: the centering
     *  test evaluates both and fails when they stack. */
    private static void centered(FontRenderer font, String text, Vector3f anchor, Vector3f right, Vector3f up, float upOffset,
                                 float size, Vector3f color, Matrix4f proj, Matrix4f view, Vector3f camPos) {
        Vector3f at = new Vector3f(anchor).add(new Vector3f(up).mul(upOffset))
            .sub(new Vector3f(right).mul(text.length() * size / 2f));
        font.renderBillboard(text, at, size, color, proj, view, camPos);
    }
}
