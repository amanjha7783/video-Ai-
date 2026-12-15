"""Score locally labeled predictions. See the README for the JSON schema."""

import argparse
import json
import unicodedata
from pathlib import Path


def distance(a, b):
    if len(a) < len(b):
        a, b = b, a
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        prev, row = row, [i]
        for j, y in enumerate(b, 1):
            row.append(min(prev[j] + 1, row[-1] + 1, prev[j - 1] + (x != y)))
    return row[-1]


def normalized(value):
    return " ".join(unicodedata.normalize("NFC", value).casefold().split())


def score(data, k=5, tolerance=2.0):
    result = {}

    def metric(name, num, den):
        result[name] = num / den if den else None

    if speech := data.get("speech"):
        for name, split in (("wer", str.split), ("cer", list)):
            pairs = [(split(normalized(x["reference"])), split(normalized(x["prediction"]))) for x in speech]
            metric(name, sum(distance(a, b) for a, b in pairs), sum(len(a) for a, b in pairs))
    if queries := data.get("queries"):
        recalls, ranks, correct, total = [], [], 0, 0
        for query in queries:
            gold = set(query["relevant"])
            if gold:
                recalls.append(len(gold.intersection(query["ranked"][:k])) / len(gold))
                ranks.append(next((1 / i for i, x in enumerate(query["ranked"], 1) if x in gold), 0))
            # Each boolean is a human judgment that a citation supports its claim.
            for supported in query.get("citation_supported", []):
                if not isinstance(supported, bool):
                    raise ValueError("citation_supported requires boolean labels")
                correct += int(supported)
                total += 1
        metric(f"recall@{k}", sum(recalls), len(recalls))
        metric("mrr", sum(ranks), len(ranks))
        metric("citation_accuracy", correct, total)
    if boards := data.get("boards"):
        hits = found = expected = 0
        for video in boards:
            gold = iter(sorted(video["reference"]))
            point = next(gold, None)
            expected += len(video["reference"])
            found += len(video["prediction"])
            for t in sorted(video["prediction"]):
                while point is not None and point < t - tolerance:
                    point = next(gold, None)
                if point is not None and abs(point - t) <= tolerance:
                    hits += 1
                    point = next(gold, None)
        metric("board_precision", hits, found)
        metric("board_recall", hits, expected)
    if pairs := data.get("duplicates"):
        metric("duplicate_accuracy", sum(p["reference"] == p["prediction"] for p in pairs), len(pairs))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("labels", type=Path)
    parser.add_argument("--k", type=int, default=5)
    parser.add_argument("--tolerance", type=float, default=2.0)
    args = parser.parse_args()
    if args.k < 1 or args.tolerance < 0:
        parser.error("k must be positive and tolerance cannot be negative")
    print(
        json.dumps(
            score(json.loads(args.labels.read_text(encoding="utf-8-sig")), args.k, args.tolerance), indent=2
        )
    )
