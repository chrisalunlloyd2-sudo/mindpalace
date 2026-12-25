package com.mindpalace.github;

import java.util.Collection;
import java.util.Collections;
import java.util.Locale;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;

/**
 * #472: deny-by-default private-repo taint for public channels.
 *
 * The scanner records which repos are private (Room.isPrivate from the GitHub
 * API); any text that NAMES one of them (whole-word, case-insensitive — repo
 * names, paths, signatures all carry the room's repo name) must be refused
 * before it reaches a public sink: the issue stream (DedupeSentinel,
 * AgentManager.raiseApprovedTopics), outbound mail, reports.
 *
 * Java counterpart of tools/outbound_gate.py's private-repo-name blocker.
 * Pure logic, no I/O. An empty name set = no-op (nothing learned yet).
 */
public final class PublicChannelGuard {
    public static final String REDACTED = "[private-repo]";

    private static final Set<String> PRIVATE = ConcurrentHashMap.newKeySet();

    private PublicChannelGuard() {}

    /** Refresh the machine-wide name set (called by the engine from room privacy). */
    public static void setPrivateRepos(Collection<String> names) {
        PRIVATE.clear();
        if (names == null) return;
        for (String n : names) {
            if (n != null && n.trim().length() >= 3) PRIVATE.add(n.trim().toLowerCase(Locale.ROOT));
        }
    }

    public static Set<String> privateRepos() {
        return Collections.unmodifiableSet(PRIVATE);
    }

    /** Does {@code text} name any repo in the machine-wide private set? */
    public static boolean namesPrivate(String text) {
        return namesPrivate(text, PRIVATE);
    }

    /** Does {@code text} name any repo in {@code names}? Boundary-aware (so
     *  "vault" does not hit "vaulting"). */
    public static boolean namesPrivate(String text, Set<String> names) {
        if (text == null || names == null || names.isEmpty()) return false;
        String low = text.toLowerCase(Locale.ROOT);
        for (String name : names) {
            if (name == null) continue;
            String n = name.toLowerCase(Locale.ROOT).trim();
            if (n.length() < 3) continue;
            int from = 0;
            while (true) {
                int i = low.indexOf(n, from);
                if (i < 0) break;
                boolean beforeOk = i == 0 || !isNameChar(low.charAt(i - 1));
                int j = i + n.length();
                boolean afterOk = j == low.length() || !isNameChar(low.charAt(j));
                if (beforeOk && afterOk) return true;
                from = i + 1;
            }
        }
        return false;
    }

    /** True when the text is safe for a public channel. */
    public static boolean allows(String text) {
        return !namesPrivate(text, PRIVATE);
    }

    public static boolean allows(String text, Set<String> names) {
        return !namesPrivate(text, names);
    }

    /** Replace every whole-word occurrence of a private repo name. */
    public static String scrub(String text, Set<String> names) {
        if (text == null || names == null || names.isEmpty()) return text;
        String out = text;
        for (String name : names) {
            if (name == null) continue;
            String n = name.trim();
            if (n.length() < 3) continue;
            StringBuilder sb = new StringBuilder();
            int i = 0;
            while (i < out.length()) {
                if (i + n.length() <= out.length()
                        && out.regionMatches(true, i, n, 0, n.length())
                        && (i == 0 || !isNameChar(out.charAt(i - 1)))
                        && (i + n.length() == out.length()
                            || !isNameChar(out.charAt(i + n.length())))) {
                    sb.append(REDACTED);
                    i += n.length();
                } else {
                    sb.append(out.charAt(i));
                    i++;
                }
            }
            out = sb.toString();
        }
        return out;
    }

    private static boolean isNameChar(char c) {
        return Character.isLetterOrDigit(c) || c == '_' || c == '-';
    }
}
