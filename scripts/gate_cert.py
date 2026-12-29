#!/usr/bin/env python3
"""gate_cert.py: the MindPalace build gate as code, with a flap guard, so "approved but not landed" always has evidence.

The gate is OPEN when a sample shows all three of:
  * C: has at least 10 GiB free (exactly 10.00 passes)
  * free RAM is at least 2000 MB (the standing floor; the QC checklist says "more than about 2 GB")
  * the disk queue is below 8 (7 passes, 8 fails)
A single sample is noise, so the verdict needs a run of samples:
  * CLOSED -> OPEN after OPEN_AFTER passing samples in a row
  * OPEN -> CLOSED after CLOSE_AFTER failing samples in a row (one blip at the boundary does not close it, and a
    reading that flips every sample never opens it)

  python scripts/gate_cert.py cert.json      # prints one certificate line; exit 0 OPEN, 3 CLOSED, 2 unreadable input

Input is the JSON gate_cert.ps1 writes ({"samples": [{"c_free_gib", "ram_free_mb", "queue_max"|"queue", ...}]}) or a
plain list of such samples. Read-only. Prints counts and readings, nothing else.
"""
import json
import sys

C_MIN_GIB = 10.0
RAM_MIN_MB = 2000
QUEUE_LIMIT = 8      # the queue must be BELOW this
OPEN_AFTER = 3
CLOSE_AFTER = 2


def queue_of(sample):
    """The disk queue of one sample: the highest of its reads, or None when it has none."""
    if "queue_max" in sample:
        return sample["queue_max"]
    q = sample.get("queue")
    if isinstance(q, (list, tuple)):
        return max(q) if q else None
    return q


def failures(sample):
    """Why this one sample fails the gate: a list of short reasons, empty when it passes. A missing reading fails."""
    out = []
    gib, ram, queue = sample.get("c_free_gib"), sample.get("ram_free_mb"), queue_of(sample)
    if not isinstance(gib, (int, float)):
        out.append("C: not read")
    elif gib < C_MIN_GIB:
        out.append("C: short %.2f GiB" % (C_MIN_GIB - gib))
    if not isinstance(ram, (int, float)):
        out.append("RAM not read")
    elif ram < RAM_MIN_MB:
        out.append("RAM short %d MB" % (RAM_MIN_MB - ram))
    if not isinstance(queue, (int, float)):
        out.append("queue not read")
    elif queue >= QUEUE_LIMIT:
        out.append("queue over by %d" % (queue - QUEUE_LIMIT + 1))
    return out


def verdict(samples, state="CLOSED"):
    """OPEN or CLOSED after walking the samples in order, starting from `state`."""
    good = bad = 0
    for s in samples:
        if failures(s):
            bad, good = bad + 1, 0
        else:
            good, bad = good + 1, 0
        if state == "CLOSED" and good >= OPEN_AFTER:
            state = "OPEN"
        elif state == "OPEN" and bad >= CLOSE_AFTER:
            state = "CLOSED"
    return state


def certificate(samples, stamp=""):
    """One line: the verdict, the counts and the readings it rests on."""
    passing = sum(1 for s in samples if not failures(s))
    last = samples[-1] if samples else {}
    why = failures(last) if samples else ["no samples"]
    return ("GATE CERT %s: %s; %d samples, %d passing; last C: %s GiB, RAM %s MB, queue %s%s"
            % (stamp or "-", verdict(samples), len(samples), passing, last.get("c_free_gib", "?"),
               last.get("ram_free_mb", "?"), queue_of(last) if last else "?",
               "; failing: " + ", ".join(why) if why else ""))


def load(path):
    """The samples in a certificate file. Raises ValueError for anything that is not one."""
    try:
        with open(path, encoding="utf-8-sig") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        raise ValueError("cannot read %s: %s" % (path, str(e)[:60]))
    samples = data.get("samples") if isinstance(data, dict) else data
    if not isinstance(samples, list) or not all(isinstance(s, dict) for s in samples):
        raise ValueError("%s has no list of samples" % path)
    return samples


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print(__doc__.split("\n\n")[2].strip())
        return 2
    try:
        samples = load(argv[0])
    except ValueError as e:
        print("GATE CERT: unreadable (%s)" % e)
        return 2
    print(certificate(samples))
    return 0 if verdict(samples) == "OPEN" else 3


if __name__ == "__main__":
    sys.exit(main())
