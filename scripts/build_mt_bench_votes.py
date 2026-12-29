"""Convert the public MT-Bench human judgments into DataQual's preference-vote CSV.

Source: https://huggingface.co/datasets/lmsys/mt_bench_human_judgments (CC BY 4.0), revision
f7d2896d2cc5d80f8b55c2bbc722613555233c25. Download the two parquet files, then:

    uv run python scripts/build_mt_bench_votes.py --human human.parquet --judge gpt4_pair.parquet

Only verdicts, model names, question ids and response word counts are kept. Conversation text is
not copied into this repository.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq

SHA256 = {
    "human": "4877bc46a40929f4082c3c79593700fb897b1d6c7f4c473032694a01322f5769",
    "judge": "57068327ffb5f8fddb15fedbbfe40b26fe862da2326331e5cf64a42320a00e71",
}
# FastChat's MT-Bench question file orders its 80 questions (ids 81-160) by category, ten each.
CATEGORIES = [
    "writing",
    "roleplay",
    "reasoning",
    "math",
    "coding",
    "extraction",
    "stem",
    "humanities",
]
VERDICTS = {"model_a": "a", "model_b": "b", "tie": "tie", "tie (inconsistent)": "inconsistent"}
FIELDS = [
    "item_id",
    "cluster_id",
    "category",
    "model_a",
    "model_b",
    "rater_id",
    "rater_type",
    "verdict",
    "length_a",
    "length_b",
]
DEFAULT_OUTPUT = Path("backend/src/dataqual/judge/data/mt_bench_votes.csv")


def convert(row: dict[str, Any], rater_type: str) -> dict[str, Any]:
    """One vote, with the two models in alphabetical order so every vote shares an item id."""
    model_a, model_b = row["model_a"], row["model_b"]
    verdict = VERDICTS[row["winner"]]
    answer = 2 * row["turn"] - 1
    words_a = len(row["conversation_a"][answer]["content"].split())
    words_b = len(row["conversation_b"][answer]["content"].split())
    if model_a > model_b:
        model_a, model_b, words_a, words_b = model_b, model_a, words_b, words_a
        verdict = {"a": "b", "b": "a"}.get(verdict, verdict)
    question = row["question_id"]
    rater = row["judge"][0] if isinstance(row["judge"], list) else row["judge"]
    return {
        "item_id": f"q{question}-t{row['turn']}-{model_a}-vs-{model_b}",
        "cluster_id": f"q{question}",
        "category": CATEGORIES[(question - 81) // 10],
        "model_a": model_a,
        "model_b": model_b,
        "rater_id": "GPT-4" if rater_type == "judge" else rater,
        "rater_type": rater_type,
        "verdict": verdict,
        "length_a": words_a,
        "length_b": words_b,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the MT-Bench preference-vote CSV.")
    parser.add_argument("--human", type=Path, required=True)
    parser.add_argument("--judge", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    rows: list[dict[str, Any]] = []
    for rater_type, path in (("judge", args.judge), ("human", args.human)):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest != SHA256[rater_type]:
            raise SystemExit(f"{path} does not match the pinned revision (sha256 {digest})")
        rows += [convert(row, rater_type) for row in pq.read_table(path).to_pylist()]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print(f"Wrote {len(rows)} votes to {args.output}")


if __name__ == "__main__":
    main()
