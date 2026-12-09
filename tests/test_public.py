"""Public checks for the sec22-audio-loudness-pipeline pipeline.

The batch below is generated deterministically so a failure is reproducible.
Nothing here measures a budget; it pins the contract the counted targets are
built on: what a batch reports about itself, what a hit looks like, how the
floor narrows a result, that the payload round-trips and that the summary
carries the documented fields.
"""

from __future__ import annotations

import json
import random
import re

from loudpipe import cache, index, pipeline, query

CODECS = ("aac", "flac", "mp3", "opus", "pcm")
LOUDNESS = (-30, -27, -24, -23, -20, -18, -16, -14, -12)
PEAKS = (-9, -6, -3, -2, -1, 0)
RUNNING = (30, 60, 120, 300, 900, 3600)
CHANNEL_COUNTS = (1, 2, 6, 8)

FLOORS = (300, 500, 700, 850)
TIGHT_FLOORS = (100, 200, 300, 400, 500, 600, 700, 800)
LIMITS = (3, 5, 8, 12)

BUCKETS = index.BUCKETS
BUCKET_BY_NAME = index.BUCKET_BY_NAME

CORPUS = 240
BAD = 20
PLANS = 36
CAPACITY = 8

SCALE_CORPUS = 2400
SCALE_BAD = 200

BUCKET_KEY = "target"
FLOOR_KEY = "min_score"
LIMIT_KEY = "limit"
HIT_KEY = "lufs"
_VOCAB_FIELD = "codec"

_NAME = re.compile(r"[a-z][a-z0-9_-]{1,15}\Z")
_DIGITS = re.compile(r"[0-9]{1,7}\Z")
_INT = re.compile(r"-?[0-9]{1,7}\Z")


def make_lines(seed, n):
    """Deterministic batch of well formed programme sheet lines."""
    rng = random.Random(seed)
    lines = []
    for position in range(n):
        codec = rng.choice(CODECS)
        if rng.random() < 0.15:
            codec = codec.upper()
        lines.append(
            "p%04d|%s|%d|%d|%d|%d"
            % (
                position + 1,
                codec,
                rng.choice(LOUDNESS),
                rng.choice(PEAKS),
                rng.choice(RUNNING),
                rng.choice(CHANNEL_COUNTS),
            )
        )
    return lines


def bad_lines():
    """Twenty malformed programme sheet lines, covering every rejection reason."""
    return [
        "not-a-programme",
        "p0001|aac|-14|-1|60",
        "p0001|aac|-14|-1|60|2|3|extra",
        "",
        "P0001|aac|-14|-1|60|2",
        "0001|aac|-14|-1|60|2",
        "p|aac|-14|-1|60|2",
        "p0001|mp4|--14|-1|60|2",
        "p0001||-14|-1|60|2",
        "p0001|aac|-61|-1|60|2",
        "p0001|aac|-14|-21|60|2",
        "p0001|aac|-14|11|60|2",
        "p0001|aac|-14|-1|0|2",
        "p0001|aac|-14|-1|7201|2",
        "p0001|aac|-14|-1|60|3",
        "p0001|aac|-14|-1|60|0",
        "p0001|aac|-14|-1|60|x",
        "p0001|aac|--14|-1|60|2",
        "p0001|aac|-14|-1|60|",
        "p0001|aac|-14|-1|60|2s",
    ]


def malformed_six():
    """One malformed line per rejection reason."""
    return [
        "not-a-programme",
        "P0002|aac|-14|-1|60|2",
        "p0002|mp4|-14|-1|60|2",
        "p0002|aac|-61|-1|60|2",
        "p0002|aac|-14|-1|60|3",
        "p0002|aac|-14|-1|60|2s",
    ]


def boundary_lines():
    """Well formed lines that sit on the documented edges."""
    return [
        "e001|pcm|-60|-20|1|1",
        "e002|aac|0|10|7200|8",
        "e003|flac|-23|-2|3600|2",
        "e004|opus|-27|-3|60|6",
    ]


def batch_with_rejects(seed, total, bad):
    """A batch of ``total`` lines that carries ``bad`` malformed lines."""
    good = make_lines(seed, total - bad)
    half = len(good) // 2
    noisy = bad_lines() * (bad // len(bad_lines()))
    return good[:half] + noisy + good[half:]


def parse_reference(lines):
    """Independent reading of a batch, used as ground truth."""
    items = []
    for line in lines:
        parts = line.strip().split("|")
        if len(parts) != 6:
            continue
        program, codec, lufs_text, peak_text, secs_text, channels_text = parts
        if not _NAME.match(program):
            continue
        codec = codec.lower()
        if codec not in CODECS:
            continue
        if not _INT.match(lufs_text) or not _INT.match(peak_text):
            continue
        if not _DIGITS.match(secs_text) or not _DIGITS.match(channels_text):
            continue
        lufs, peak = int(lufs_text), int(peak_text)
        secs, channels = int(secs_text), int(channels_text)
        if not -60 <= lufs <= 0:
            continue
        if not -20 <= peak <= 10:
            continue
        if not 1 <= secs <= 7200:
            continue
        if channels not in (1, 2, 6, 8):
            continue
        items.append(
            {
                "id": len(items),
                "program": program,
                "codec": codec,
                "lufs": lufs,
                "peak": peak,
                "secs": secs,
                "channels": channels,
            }
        )
    return items


def ref_score(item, bucket):
    """Predicted conformance score for one programme sheet at one delivery target."""
    diff = abs(item["lufs"] - bucket["lufs"])
    over = max(0, item["peak"] - bucket["ceiling"])
    return min(1000, max(0, 1000 - diff * 22 - over * 60))


def ref_feeds(item, bucket):
    """True when the delivery target takes this programme sheet."""
    return item["codec"] in bucket["codecs"]


def ref_hits(items, spec):
    bucket = BUCKET_BY_NAME[spec[BUCKET_KEY]]
    rows = []
    for item in items:
        if not ref_feeds(item, bucket):
            continue
        score = ref_score(item, bucket)
        if score < spec[FLOOR_KEY]:
            continue
        rows.append((score, item))
    rows.sort(key=lambda pair: (-pair[0], pair[1]["program"]))
    return [
        {
            "id": item["program"],
            BUCKET_KEY: bucket["name"],
            "score": score,
            HIT_KEY: item["lufs"],
        }
        for score, item in rows[: spec[LIMIT_KEY]]
    ]


def spec_of(bucket, floor, limit):
    return {BUCKET_KEY: bucket, FLOOR_KEY: floor, LIMIT_KEY: limit}


def make_plans(seed, n, limit=None):
    rng = random.Random(seed)
    floors = FLOORS if limit is None else TIGHT_FLOORS
    plans = []
    seen = set()
    attempts = 0
    while len(plans) < n:
        attempts += 1
        if attempts > 20000:
            raise ValueError("cannot build %d distinct plans" % n)
        spec = spec_of(
            rng.choice([bucket["name"] for bucket in BUCKETS]),
            rng.choice(floors),
            limit if limit is not None else rng.choice(LIMITS),
        )
        key = (spec[BUCKET_KEY], spec[FLOOR_KEY], spec[LIMIT_KEY])
        if key in seen:
            continue
        seen.add(key)
        plans.append(spec)
    return plans


def expected_indexed(items):
    total = 0
    for item in items:
        for bucket in BUCKETS:
            if ref_feeds(item, bucket):
                total += 1
    return total


def top_vocab(items, top=3):
    counts = {}
    for item in items:
        counts[item[_VOCAB_FIELD]] = counts.get(item[_VOCAB_FIELD], 0) + 1
    ranked = sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))[:top]
    return [[name, count] for name, count in ranked]


def f1(got, want):
    got_ids = {hit["id"] for hit in got}
    want_ids = {hit["id"] for hit in want}
    if not want_ids:
        return 1.0 if not got_ids else 0.0
    if not got_ids:
        return 0.0
    common = len(got_ids & want_ids)
    if not common:
        return 0.0
    precision = common / len(got_ids)
    recall = common / len(want_ids)
    return 2 * precision * recall / (precision + recall)


def ids(hits):
    return [hit["id"] for hit in hits]


EXPECTED_FIELDS = {
    "programs",
    "rejected",
    "reject_reasons",
    "total",
    "indexed",
    "plans",
    "candidates",
    "cache_hits",
    "cache_misses",
    "top_codecs",
    "version",
}


def test_batch_counts_clean_and_malformed():
    lines = make_lines(600, 40) + bad_lines()
    state = pipeline.build(lines)
    report = pipeline.summarize(state)
    assert report["programs"] == 40
    assert report["rejected"] == len(bad_lines())
    assert report["total"] == len(lines)
    assert sum(report["reject_reasons"].values()) == len(bad_lines())


def test_plan_shape_and_order():
    lines = make_lines(600 + 1, 60)
    state = pipeline.build(lines)
    spec = spec_of("t-stream", 300, 5)
    answer = pipeline.plan(state, spec)
    assert answer["ok"] is True
    hits = answer["hits"]
    assert isinstance(hits, list) and len(hits) == 5
    for hit in hits:
        assert set(hit) == {"id", BUCKET_KEY, "score", HIT_KEY}
        assert isinstance(hit["id"], str)
        assert hit[BUCKET_KEY] == "t-stream"
        assert isinstance(hit["score"], int) and not isinstance(hit["score"], bool)
        assert isinstance(hit[HIT_KEY], int) and not isinstance(hit[HIT_KEY], bool)
    order = [(-hit["score"], hit["id"]) for hit in hits]
    assert order == sorted(order)


def test_score_floor_narrows_result():
    lines = make_lines(600 + 2, 80)
    items = parse_reference(lines)
    state = pipeline.build(lines)
    for spec in (
        spec_of("t-stream", 300, 4),
        spec_of("t-broadcast", 500, 3),
        spec_of("t-cinema", 700, 6),
    ):
        got = ids(pipeline.plan(state, spec)["hits"])
        want = ids(ref_hits(items, spec))
        assert got == want, spec


def test_serialized_payload_roundtrips():
    lines = make_lines(600 + 3, 60) + bad_lines()
    items = parse_reference(lines)
    state = pipeline.build(lines)
    data = index.serialize(state["index"])
    assert isinstance(data, bytes) and data
    restored = index.deserialize(data)
    assert index.serialize(restored) == data
    for spec in (
        spec_of("t-stream", 300, 4),
        spec_of("t-broadcast", 500, 2),
        spec_of("t-cinema", 700, 6),
    ):
        from_copy = query.run(restored, cache.Cache(8), spec)
        assert ids(from_copy) == ids(ref_hits(items, spec)), spec


def test_summary_schema_and_rendered_text():
    lines = make_lines(600 + 4, 50)
    state = pipeline.build(lines)
    assert pipeline.plan(state, spec_of("t-stream", 300, 3))["ok"] is True
    report = pipeline.summarize(state)
    assert set(report) == EXPECTED_FIELDS
    assert report["version"] == "1"
    assert report["plans"] == 1
    assert report["programs"] == 50
    assert report["indexed"] == expected_indexed(parse_reference(lines))
    rendered = pipeline.text(state)
    parsed = json.loads(rendered)
    assert parsed == report
    assert parsed["top_codecs"]
    for entry in parsed["top_codecs"]:
        assert isinstance(entry, list) and len(entry) == 2
        assert isinstance(entry[0], str) and isinstance(entry[1], int)
