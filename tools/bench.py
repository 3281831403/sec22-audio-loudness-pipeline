"""Print the current value of every counted target next to its threshold.

Run from the repository root::

    python tools/bench.py

The batch is generated here, so the numbers move only when the implementation
moves.  Every line is one target: current value, comparison, threshold, verdict.
"""

from __future__ import annotations

import random
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from loudpipe import Meter, index, pipeline  # noqa: E402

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


SEED = 600

ACC_MIN = 0.98
PLAN_OPS_MAX = 483
TIGHT_OPS_MAX = 76
WARM_RATIO_MAX = 0.05
INDEX_BYTES_MAX = 3642
BUILD_OPS_MAX = 934
SCALE_BUILD_OPS_MAX = 9417
SCALE_PLAN_OPS_MAX = 483
SCALE_TIGHT_OPS_MAX = 76
SCALE_BYTES_MAX = 35062

ACCEPTED_EXPECT = CORPUS - BAD
SCALE_ACCEPTED_EXPECT = SCALE_CORPUS - SCALE_BAD


def rows():
    out = []
    lines = batch_with_rejects(SEED + 9, CORPUS, BAD)

    build_meter = Meter()
    state = pipeline.build(lines, capacity=CAPACITY, meter=build_meter)
    out.append(("intake ops", build_meter.ops, "<=", BUILD_OPS_MAX))

    report = pipeline.summarize(state)
    out.append(("programs accepted", report.get("programs"), "==", ACCEPTED_EXPECT))
    out.append(("lines rejected", report.get("rejected"), "==", BAD))

    payload_lines = batch_with_rejects(SEED + 8, CORPUS, BAD)
    payload_state = pipeline.build(payload_lines, capacity=CAPACITY)
    out.append(
        ("serialized bytes", len(index.serialize(payload_state["index"])), "<=", INDEX_BYTES_MAX)
    )

    plan_lines = batch_with_rejects(SEED + 4, CORPUS, BAD)
    plan_reference = parse_reference(plan_lines)
    plan_state = pipeline.build(plan_lines, capacity=CAPACITY)
    plans = make_plans(SEED + 103, PLANS)
    scores = []
    for spec in plans:
        got = pipeline.plan(plan_state, spec)["hits"]
        scores.append(f1(got, ref_hits(plan_reference, spec)))
    out.append(("mean quality f1", round(sum(scores) / len(scores), 4), ">=", ACC_MIN))
    out.append(("plan ops (36)", plan_state["meter"].ops, "<=", PLAN_OPS_MAX))

    tight_lines = batch_with_rejects(SEED + 5, CORPUS, BAD)
    tight_state = pipeline.build(tight_lines, capacity=CAPACITY)
    for spec in make_plans(SEED + 111, PLANS, limit=1):
        pipeline.plan(tight_state, spec)
    out.append(("plan ops (limit 1)", tight_state["meter"].ops, "<=", TIGHT_OPS_MAX))

    warm_lines = batch_with_rejects(SEED + 6, CORPUS, BAD)
    warm_reference = parse_reference(warm_lines)
    warm_state = pipeline.build(warm_lines, capacity=CAPACITY)
    warm_specs = [
        spec_of(BUCKETS[position % 5]["name"], FLOORS[position % 4], 5)
        for position in range(8)
    ]
    before = warm_state["meter"].ops
    first = [pipeline.plan(warm_state, spec)["hits"] for spec in warm_specs]
    first_cost = warm_state["meter"].ops - before
    before = warm_state["meter"].ops
    second = [pipeline.plan(warm_state, spec)["hits"] for spec in warm_specs]
    second_cost = warm_state["meter"].ops - before
    ratio = 1.0 if not first_cost else second_cost / first_cost
    out.append(("warm/cold ops ratio", round(ratio, 3), "<=", WARM_RATIO_MAX))
    warm_wrong = sum(
        1
        for spec, hits in zip(warm_specs, second)
        if f1(hits, ref_hits(warm_reference, spec)) < 1.0
    )
    out.append(("warm plans wrong", warm_wrong, "==", 0))

    cold = pipeline.build(plan_lines, capacity=CAPACITY)
    mismatches = 0
    for spec in plans[:12]:
        want = ref_hits(plan_reference, spec)
        a = pipeline.plan(cold, spec)["hits"]
        b = pipeline.plan(cold, spec)["hits"]
        if a != b or f1(a, want) < 1.0:
            mismatches += 1
    out.append(("consistency mismatches", mismatches, "==", 0))

    capacity_wrong = 0
    for capacity in (0, 1, 3, 8):
        probe = pipeline.build(plan_lines, capacity=capacity)
        for spec in plans[:8]:
            if pipeline.plan(probe, spec)["hits"] != ref_hits(plan_reference, spec):
                capacity_wrong += 1
    out.append(("answers vs capacity", capacity_wrong, "==", 0))

    store = pipeline.build(plan_lines, capacity=4)
    for spec in make_plans(SEED + 33, 20):
        pipeline.plan(store, spec)
    out.append(("store size at cap 4", store["cache"].stats()["size"], "<=", 4))

    good = make_lines(SEED + 24, ACCEPTED_EXPECT)
    poisoned = pipeline.build(
        good[:90] + [bad_lines()[3]] + good[90:],
        capacity=CAPACITY,
    )
    poison_report = pipeline.summarize(poisoned)
    out.append(("programs kept", poison_report.get("programs"), "==", ACCEPTED_EXPECT))

    probe = pipeline.build(plan_lines, capacity=CAPACITY)
    before_text = pipeline.text(probe)
    before_bytes = index.serialize(probe["index"])
    leaked = 0
    for spec in (
        {BUCKET_KEY: BUCKETS[0]["name"], FLOOR_KEY: 400, LIMIT_KEY: 5, "extra": 1},
        {BUCKET_KEY: "bad-bucket", FLOOR_KEY: 400, LIMIT_KEY: 5},
        {BUCKET_KEY: BUCKETS[0]["name"], FLOOR_KEY: -1, LIMIT_KEY: 5},
        {BUCKET_KEY: BUCKETS[0]["name"], FLOOR_KEY: 400, LIMIT_KEY: 0},
        {BUCKET_KEY: BUCKETS[0]["name"], FLOOR_KEY: 400, LIMIT_KEY: 99},
        {BUCKET_KEY: BUCKETS[0]["name"], FLOOR_KEY: True, LIMIT_KEY: 5},
        {BUCKET_KEY: BUCKETS[0]["name"], FLOOR_KEY: 400, LIMIT_KEY: "5"},
        {BUCKET_KEY: 7, FLOOR_KEY: 400, LIMIT_KEY: 5},
        {BUCKET_KEY: BUCKETS[0]["name"], FLOOR_KEY: 400},
        "not a plan",
    ):
        try:
            answer = pipeline.plan(probe, spec)
            if answer.get("ok"):
                leaked += 1
        except Exception:
            leaked += 1
    if pipeline.text(probe) != before_text or index.serialize(probe["index"]) != before_bytes:
        leaked += 1
    out.append(("bad plans accepted", leaked, "==", 0))

    malformed_state = pipeline.build(bad_lines(), capacity=CAPACITY)
    malformed_report = pipeline.summarize(malformed_state)
    out.append(("malformed rejected", malformed_report.get("rejected"), "==", len(bad_lines())))

    one = pipeline.build(plan_lines, capacity=CAPACITY)
    two = pipeline.build(plan_lines, capacity=CAPACITY)
    same_bytes = index.serialize(one["index"]) == index.serialize(two["index"])
    out.append(("identical bytes", 1 if same_bytes else 0, "==", 1))
    same_text = pipeline.text(one) == pipeline.text(two)
    out.append(("identical summary", 1 if same_text else 0, "==", 1))

    scale_lines = batch_with_rejects(SEED + 31, SCALE_CORPUS, SCALE_BAD)
    scale_meter = Meter()
    scale_state = pipeline.build(scale_lines, capacity=CAPACITY, meter=scale_meter)
    out.append(("intake ops (scale)", scale_meter.ops, "<=", SCALE_BUILD_OPS_MAX))
    out.append(
        (
            "programs accepted (scale)",
            pipeline.summarize(scale_state).get("programs"),
            "==",
            SCALE_ACCEPTED_EXPECT,
        )
    )
    out.append(
        (
            "serialized bytes (scale)",
            len(index.serialize(scale_state["index"])),
            "<=",
            SCALE_BYTES_MAX,
        )
    )
    for spec in make_plans(SEED + 72, PLANS):
        pipeline.plan(scale_state, spec)
    out.append(("plan ops (scale)", scale_state["meter"].ops, "<=", SCALE_PLAN_OPS_MAX))
    scale_tight = pipeline.build(scale_lines, capacity=CAPACITY)
    for spec in make_plans(SEED + 73, PLANS, limit=1):
        pipeline.plan(scale_tight, spec)
    out.append(("plan ops (scale, limit 1)", scale_tight["meter"].ops, "<=", SCALE_TIGHT_OPS_MAX))
    return out


def main():
    print("%-26s %14s %5s %-10s %s" % ("target", "value", "", "threshold", "verdict"))
    failures = 0
    try:
        measured = rows()
    except Exception as exc:  # pragma: no cover - the initial build can raise
        print("measurement failed: %r" % (exc,))
        return 1
    for name, value, op, limit in measured:
        if op == "<=":
            ok = value is not None and value <= limit
        elif op == ">=":
            ok = value is not None and value >= limit
        else:
            ok = value == limit
        failures += 0 if ok else 1
        print(
            "%-26s %14s %5s %-10s %s"
            % (name, value, "", op + " " + str(limit), "PASS" if ok else "FAIL")
        )
    print("\n%d/%d targets met" % (len(measured) - failures, len(measured)))
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
