"""Bounded deterministic offline numeric classification. No network, code or raw text ingestion."""
import csv
import hashlib
import hmac
import io
import json
import re
from decimal import Decimal, InvalidOperation
from fractions import Fraction

MAX_BYTES = 1_000_000
MAX_ROWS = 10_000
MAX_FEATURES = 16

def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode()


def sha(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def parse(raw, expected):
    if not 0 < len(raw) <= MAX_BYTES or not re.fullmatch("[0-9a-f]{64}", expected):
        raise ValueError("Invalid size or digest")
    if not hmac.compare_digest(hashlib.sha256(raw).hexdigest(), expected):
        raise ValueError("Digest mismatch")
    reader = csv.reader(io.StringIO(raw.decode("utf-8"), newline=""), strict=True)
    header = next(reader, None)
    if header is None or not 3 <= len(header) <= MAX_FEATURES + 2 or header[:2] != ["split", "label"]:
        raise ValueError("Expected split,label,f1,...")
    if header[2:] != [f"f{i}" for i in range(1, len(header)-1)]:
        raise ValueError("Use numbered anonymized numeric features")
    data = {"train": [], "test": []}
    seen = {}
    for n, row in enumerate(reader, 1):
        if n > MAX_ROWS or len(row) != len(header) or row[0] not in data or row[1] not in ("0", "1"):
            raise ValueError("Invalid row")
        # Fixed-point millionths prevent floating point and huge exponent differences.
        values = []
        for cell in row[2:]:
            if not re.fullmatch(r"(?:0(?:\.[0-9]{1,6})?|1(?:\.0{1,6})?)", cell):
                raise ValueError("Only [0,1] numeric features to six places")
            values.append(int(Decimal(cell) * 1_000_000))
        vector = tuple(values)
        if vector in seen:
            raise ValueError("Duplicate feature vector (avoid test leakage)")
        seen[vector] = row[0]
        data[row[0]].append((int(row[1]), vector))
    for rows in data.values():
        if min(sum(label == 0 for label, _ in rows), sum(label == 1 for label, _ in rows)) < 10:
            raise ValueError("Require at least ten examples of each class in each split")
    return data, len(header) - 2


def evaluate(raw, expected):
    data, width = parse(raw, expected)
    counts = [sum(label == k for label, _ in data["train"]) for k in (0, 1)]
    majority = int(counts[1] > counts[0])
    sums = [[sum(v[i] for label, v in data["train"] if label == k) for i in range(width)] for k in (0, 1)]
    # Rational arithmetic and deterministic tie breaker: class 0.
    centroids = [[Fraction(n, counts[k]) for n in sums[k]] for k in (0, 1)]
    def nearest(v):
        distances = [sum((Fraction(x) - center)**2 for x, center in zip(v, c, strict=True)) for c in centroids]
        return int(distances[1] < distances[0])
    def metrics(predict):
        tn = fp = fn = tp = 0
        for label, v in data["test"]:
            got = predict(v)
            if label == 0:
                if got == 0: tn += 1
                else: fp += 1
            elif got == 0: fn += 1
            else: tp += 1
        return {"tn": tn, "fp": fp, "fn": fn, "tp": tp, "test_rows": tn+fp+fn+tp,
                "accuracy": round((tn+tp)/(tn+fp+fn+tp), 6)}
    return {
        "algorithm_version": "numeric-classification-v1",
        "dataset_sha256": expected,
        "feature_count": width,
        "train_rows": len(data["train"]),
        "test_rows": len(data["test"]),
        "experiments": [
            {"algorithm": "majority", "model": {"class": majority}, "metrics": metrics(lambda _: majority)},
            {"algorithm": "nearest_centroid", "model": {"counts": counts, "sums": sums, "scale": 1_000_000}, "metrics": metrics(nearest)},
        ],
    }


def main():
    import argparse
    import sys
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--authorized", action="store_true")
    args = parser.parse_args()
    if not args.authorized:
        parser.exit(1, "Dataset authorization required.\n")
    try:
        result = evaluate(sys.stdin.buffer.read(MAX_BYTES+1), args.sha256)
        print(canonical({"result": result, "sha256": sha(result)}).decode())
    except (ValueError, csv.Error, InvalidOperation, OverflowError):
        parser.exit(1, "Dataset verification failed.\n")


if __name__ == "__main__":
    main()
