"""Intake for raw programme sheet lines.

The collector that hands these lines over already drops most of the junk
upstream, so intake stays forgiving: a line that splits into 6 segments is
kept, and a number that does not parse becomes zero rather than costing the
whole record.  Downstream stages assume the documented segments are present.

Each line is charged one unit for the split plus one unit per segment
normalised, so a normal line costs three units."""

from __future__ import annotations

from . import Meter


def _bump(reasons, code):
    reasons[code] = reasons.get(code, 0) + 1


def _number(text):
    try:
        return int(text)
    except ValueError:
        return 0


def parse_lines(lines, meter=None):
    """Split raw lines into records.

    Returns ``(records, reasons)``.  ``reasons`` maps a short code to the number
    of lines dropped for it; ids are assigned in acceptance order starting at 0.
    """
    meter = meter if meter is not None else Meter()
    records = []
    reasons = {}
    for line in lines:
        meter.charge(1)
        parts = line.strip().split("|")
        if len(parts) != 6:
            _bump(reasons, "bad_fields")
            continue
        meter.charge(2)
        program = parts[0]
        codec = parts[1].strip()
        records.append(
            {
                "id": len(records),
                "program": program,
                "codec": codec,
                "lufs": _number(parts[2]),
                "peak": _number(parts[3]),
                "secs": _number(parts[4]),
                "channels": _number(parts[5]),
            }
        )
    return records, reasons
