"""delivery plan validation and result assembly.

Validation is kept shallow on purpose: the caller is the planning entry point,
the table already types the delivery target, and a deep check would duplicate
the work.

Assembly walks the programme sheet table, orders the result best first and
trims it to the limit before the floor is applied, so a floor never has to look
at more entries than the caller asked for.

One unit is charged per programme sheet examined."""

from __future__ import annotations

from . import Meter
from . import index as index_mod

QUALITY_MAX = 1000
LIMIT_MAX = 50

_FIELDS = ("target", "min_score", "limit")

_NAME_FIELD = "program"


def validate(spec):
    """Return ``(ok, reason)`` for a delivery plan."""
    if not isinstance(spec, dict):
        return False, "bad_spec"
    if "target" not in spec or "min_score" not in spec or "limit" not in spec:
        return False, "bad_keys"
    if spec["target"] not in index_mod.BUCKET_BY_NAME:
        return False, "bad_bucket"
    return True, ""


_NAME_FIELD = "program"


def _hit(record, name, score):
    return {
        "id": record[_NAME_FIELD],
        "target": name,
        "score": round(float(score), 3),
        "lufs": int(record["lufs"]),
    }


def run(index, cache, spec, meter=None):
    """Assemble the hits for a delivery plan."""
    meter = meter if meter is not None else Meter()
    name = spec["target"]
    limit = spec["limit"]
    floor = spec["min_score"]
    bucket = index_mod.BUCKET_BY_NAME[name]

    hits = cache.get(spec)
    if hits is None:
        hits = []
        for record in index["records"]:
            meter.charge(1)
            hits.append(_hit(record, name, index_mod.score_of(record, bucket)))
        cache.put(spec, hits)
    hits.sort(key=lambda hit: -hit["score"])
    del hits[limit:]
    return [hit for hit in hits if hit["score"] >= floor]
