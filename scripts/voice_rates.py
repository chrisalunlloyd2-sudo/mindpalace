#!/usr/bin/env python3
"""voice_rates.py — weekly refusal/echo rates for the guide chat (#501, steps 174/177).

AgentManager.onUserChat records three `chat` telemetry events per guide reply
(Telemetry.CHAT): `reply` (always), `echo` (VoiceGuard.echoesKit matched — the
kit was parroted back and stripped) and `refusal` (VoiceGuard.isRefusal — the
box_voice detector). This module counts them over a window and renders the
weekly-report line; scout_bot.weekly_report() embeds it.
"""
import sqlite3

_EVENTS = (("reply", "replies"), ("echo", "echoes"), ("refusal", "refusals"))


def voice_rates(db_path, since_ms):
    """{'replies','echoes','refusals','refusal_rate','echo_rate'} for ts > since_ms.

    Rates are fractions of replies (None when there were no replies). A missing
    or unreadable DB yields all zeros — the caller prints the n/a line.
    """
    out = {"replies": 0, "echoes": 0, "refusals": 0, "refusal_rate": None, "echo_rate": None}
    try:
        c = sqlite3.connect("file:%s?mode=ro" % db_path, uri=True)
        try:
            for ev, key in _EVENTS:
                out[key] = c.execute(
                    "SELECT COUNT(*) FROM events WHERE ts>? AND category='chat' AND event=?",
                    (since_ms, ev)).fetchone()[0]
        finally:
            c.close()
    except sqlite3.Error:
        return out
    if out["replies"]:
        out["refusal_rate"] = out["refusals"] / out["replies"]
        out["echo_rate"] = out["echoes"] / out["replies"]
    return out


def voice_rate_line(v):
    """Weekly-report line for the voice rates (step 177: Hermes posts the report)."""
    if not v.get("replies"):
        return "- voice: 0 guide replies in the last 7d (refusal n/a, echo n/a)"
    return ("- voice: %d replies, %d refusals (%.0f%%), %d echoes (%.0f%%)"
            % (v["replies"], v["refusals"], 100.0 * v["refusal_rate"],
               v["echoes"], 100.0 * v["echo_rate"]))
