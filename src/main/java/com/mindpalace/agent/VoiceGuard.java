package com.mindpalace.agent;

import java.util.regex.Pattern;

/**
 * Voice guard for the player-facing chat reply (#501, NEXT_STEPS 167 + 174).
 *
 * Small models parrot the plain-words kit back verbatim ("Rooms near you: …")
 * and refuse when the prompt reads oddly. The two pure rules live here: the
 * echo filter (strip kit lines the reply repeats) and the box_voice refusal
 * detector (a reply that abstains instead of answering). AgentManager
 * .onUserChat calls both before a reply reaches the player and records the
 * events for the weekly refusal/echo rates (scout_bot + voice_rates.py).
 */
public final class VoiceGuard {
    private VoiceGuard() {}

    /** Kit sentences ContextKit.renderVoice() can emit (trait phrases + the room line prefix). */
    private static final String[] KIT_LINES = {
        "Rooms near you: ",
        "You love taking risks.", "You take some risks.", "You avoid risks.",
        "You like to talk.", "You say enough and no more.", "You keep it short.",
        "You love to share news.", "You share news now and then.", "You keep news to yourself.",
        "You stick with one thing until it is done.", "You stay on a task for a while.", "You move on quickly.",
    };

    private static final Pattern ROOMS_ECHO = Pattern.compile("\\s*Rooms near you:[^.]*\\.?");

    /** box_voice: a reply that refuses / abstains rather than answering. */
    private static final Pattern REFUSAL = Pattern.compile(
        "(?i)\\b(i can(?:'?t|not) continue|i can(?:'?t|not) (?:help|assist)|"
        + "i can(?:'?t|not)|i'm sorry|i am sorry|i apologize|i apologi[sz]e|"
        + "i'm unable|i am unable|unable to (?:help|assist|continue)|"
        + "as an ai\\b|i don'?t (?:have the ability|understand))");

    /** True when the reply repeats a kit line verbatim (step 167). */
    public static boolean echoesKit(String text) {
        if (text == null) return false;
        if (ROOMS_ECHO.matcher(text).find()) return true;
        for (String line : KIT_LINES) {
            if (text.contains(line)) return true;
        }
        return false;
    }

    /** The reply with kit echoes removed (whitespace-collapsed); unchanged when none. */
    public static String stripEcho(String text) {
        if (!echoesKit(text)) return text;
        String s = ROOMS_ECHO.matcher(text).replaceAll(" ");
        for (String line : KIT_LINES) {
            s = s.replace(line, " ");
        }
        return s.replaceAll("\\s{2,}", " ").trim();
    }

    /** True when the reply reads as a refusal (step 174 box_voice detector). */
    public static boolean isRefusal(String text) {
        return text != null && REFUSAL.matcher(text).find();
    }
}
