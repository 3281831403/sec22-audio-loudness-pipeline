"""conformance score estimates and delivery target postings.

Every accepted programme sheet is filed under every delivery target, so a
delivery plan can walk the short list for its delivery target instead of the
whole batch.  The estimate is the share of the delivery target baseline the
source reaches, worked out from the programme sheet numbers.

Serialisation writes the whole structure out as JSON with one space of
indentation: easy to inspect by hand, which matters while the table is still
moving.

One unit is charged per placement."""

from __future__ import annotations

import json
import time

from . import Meter

BUCKETS = (
    {"name": "t-stream", "lufs": -14, "ceiling": -1,
     "codecs": ("aac", "flac", "opus", "pcm")},
    {"name": "t-podcast", "lufs": -16, "ceiling": -1,
     "codecs": ("aac", "mp3", "opus")},
    {"name": "t-broadcast", "lufs": -23, "ceiling": -2,
     "codecs": ("aac", "flac", "pcm")},
    {"name": "t-cinema", "lufs": -27, "ceiling": -3,
     "codecs": ("flac", "pcm")},
    {"name": "t-archive", "lufs": -20, "ceiling": -1,
     "codecs": ("flac", "opus", "pcm")},
)

BUCKET_BY_NAME = {bucket["name"]: bucket for bucket in BUCKETS}

QUALITY_MAX = 1000

FIELDS = ("program", "codec", "lufs", "peak", "secs", "channels")
_NAME_FIELD = "program"
_NUM_FIELDS = ("lufs", "peak", "secs", "channels")
_VOCAB_FIELD = "codec"

_MAGIC = "LDP1"


def score_of(record, bucket):
    """Predicted conformance score for one programme sheet at one delivery target."""
    diff = record["lufs"] - bucket["lufs"]
    score = 1000 - diff * 22
    return round(float(score), 3)


def feeds(record, bucket):
    """True when the delivery target can take this programme sheet."""
    return record["codec"] in bucket["codecs"]


def _structure(records, postings):
    return {
        "records": list(records),
        "buckets": [dict(bucket) for bucket in BUCKETS],
        "postings": postings,
        "indexed": sum(len(ids) for ids in postings.values()),
    }


def build(records, meter=None):
    """File every programme sheet under every delivery target; one unit per placement."""
    meter = meter if meter is not None else Meter()
    postings = {bucket["name"]: [] for bucket in BUCKETS}
    for record in records:
        for bucket in BUCKETS:
            meter.charge(1)
            postings[bucket["name"]].append(record["id"])
    return _structure(records, postings)


def serialize(index):
    """Write the index out as bytes."""
    payload = {
        "magic": _MAGIC,
        "written_at": round(time.time(), 6),
        "records": index["records"],
        "postings": index["postings"],
    }
    return json.dumps(payload, indent=1).encode("utf-8")


def deserialize(data):
    """Rebuild an index from :func:`serialize` output."""
    payload = json.loads(data.decode("utf-8"))
    if payload.get("magic") != _MAGIC:
        raise ValueError("unknown index payload")
    postings = {name: list(ids) for name, ids in payload["postings"].items()}
    return _structure(payload["records"], postings)
