"""Evidence for the judge audit: published-number reproduction and interval validity.

1. Reproduce the agreement table of Zheng et al. (2023, Table 5) from the raw votes.
2. Check the prediction-powered estimator: draw small human samples from the real votes, combine
   them with GPT-4 verdicts, and compare interval width and coverage with human votes alone.
3. Check the cluster-robust agreement interval against a naive one on simulated correlated votes.

Usage: uv run python scripts/evaluate_judge_audit.py --output docs/evidence/judge-audit
"""

from __future__ import annotations

import argparse
import json
from itertools import combinations
from pathlib import Path
from typing import Any

import numpy as np
from dataqual.judge import audit_votes, load_reference_votes
from dataqual.judge.audit import _collapse, _estimate, _Ratio, _score, prediction_powered_mean
from scipy import stats

PUBLISHED = {
    # turn: (judge-human S1, n, judge-human S2, n, human-human S1, n, human-human S2, n)
    1: (66, 1343, 85, 859, 63, 721, 81, 479),
    2: (66, 1325, 85, 864, 67, 707, 82, 474),
}
SEED = 20261229


def reproduce() -> list[dict[str, Any]]:
    table = load_reference_votes()
    judge = table.judges[0]
    rows = []
    for turn, published in PUBLISHED.items():
        counts = np.zeros((4, 2))
        for item in table.items:
            if f"-t{turn}-" not in item.item_id:
                continue
            # The paper's human column excludes the authors' own votes.
            votes = [(r, v) for r, v in item.human if not r.startswith("author")]
            verdict = _collapse(item.judge[judge])
            pairs = [(verdict, v, 0) for _, v in votes]
            pairs += [(x, y, 2) for (a, x), (b, y) in combinations(votes, 2) if a != b]
            for left, right, row in pairs:
                counts[row] += (left == right, 1)
                if "tie" not in (left, right):
                    counts[row + 1] += (left == right, 1)
        for index, name in enumerate(
            ["judge-human", "judge-human, no ties", "human-human", "human-human, no ties"]
        ):
            hits, trials = counts[index]
            rows.append(
                {
                    "turn": turn,
                    "comparison": name,
                    "published_percent": published[2 * index],
                    "published_votes": published[2 * index + 1],
                    "reproduced_percent": round(100 * hits / trials, 1),
                    "reproduced_votes": int(trials),
                }
            )
    return rows


def ppi_study(replicates: int) -> list[dict[str, Any]]:
    """Real votes as the population, so the true human win rate is known exactly."""
    table = load_reference_votes()
    judge = table.judges[0]
    rng = np.random.default_rng(SEED)
    rows = []
    models = sorted({m for item in table.items for m in (item.model_a, item.model_b)})
    for n in (50, 100, 200):
        for model in models:
            pool = [i for i in table.items if i.human and model in (i.model_a, i.model_b)]
            human, machine = [], []
            for item in pool:
                side: Any = "a" if item.model_a == model else "b"
                human.append(np.mean([_score(v, side) for _, v in item.human]))
                machine.append(_score(item.judge[judge], side))
            people, scores = np.array(human), np.array(machine)
            truth, extra = float(people.mean()), 4000
            covered, widths, judge_error = np.zeros(2), np.zeros(2), float(scores.mean()) - truth
            critical = float(stats.t.ppf(0.975, n - 1))
            for _ in range(replicates):
                labelled = rng.integers(len(pool), size=n)
                other = rng.integers(len(pool), size=extra)
                value, _, influence = prediction_powered_mean(
                    people[labelled],
                    scores[labelled],
                    scores[other],
                    np.arange(n),
                    np.arange(n, n + extra),
                    n + extra,
                )
                sample = people[labelled]
                spread = [
                    critical * float(sample.std(ddof=1)) / np.sqrt(n),
                    critical * float(np.sqrt(np.sum(influence**2) * n / (n - 1))),
                ]
                covered += [
                    abs(float(sample.mean()) - truth) <= spread[0],
                    abs(value - truth) <= spread[1],
                ]
                widths += spread
            covered, widths = covered / replicates, widths / replicates
            rows.append(
                {
                    "model": model,
                    "human_labels": n,
                    "human_only_coverage": round(float(covered[0]), 3),
                    "combined_coverage": round(float(covered[1]), 3),
                    "human_only_half_width": round(float(widths[0]), 4),
                    "combined_half_width": round(float(widths[1]), 4),
                    "labels_saved": round(1 - float((widths[1] / widths[0]) ** 2), 3),
                    "judge_only_error": round(judge_error, 3),
                }
            )
    return rows


def coverage_study(replicates: int) -> list[dict[str, Any]]:
    """Votes on one prompt share its difficulty; intervals that ignore this are too narrow."""
    rng = np.random.default_rng(SEED + 1)
    rows = []
    for clusters in (10, 40, 80):
        robust = naive = 0
        order = {str(c): c for c in range(clusters)}
        for _ in range(replicates):
            difficulty = rng.beta(4, 2, clusters)
            sizes = rng.integers(10, 60, clusters)
            hits = rng.binomial(sizes, difficulty)
            ratio = _Ratio(order)
            ratio.hits[:], ratio.trials[:] = hits, sizes
            result = _estimate(ratio.value, ratio.influence, clusters, int(sizes.sum()), (0, 1))
            assert result.lower is not None and result.upper is not None
            robust += result.lower <= 4 / 6 <= result.upper
            error = 1.96 * np.sqrt(ratio.value * (1 - ratio.value) / sizes.sum())
            naive += abs(ratio.value - 4 / 6) <= error
        rows.append(
            {
                "prompts": clusters,
                "cluster_robust_coverage": round(robust / replicates, 3),
                "naive_coverage": round(naive / replicates, 3),
            }
        )
    return rows


def markdown(result: dict[str, Any]) -> str:
    lines = [
        "# Judge audit evidence",
        "",
        "Generated by `scripts/evaluate_judge_audit.py`. Data: MT-Bench human judgments, Zheng et",
        "al. (2023), CC BY 4.0.",
        "",
        "## 1. Published agreement numbers, recomputed from the raw votes",
        "",
        "| Turn | Comparison | Published | Reproduced |",
        "| ---: | --- | ---: | ---: |",
    ]
    lines += [
        f"| {r['turn']} | {r['comparison']} | {r['published_percent']}% ({r['published_votes']}) "
        f"| {r['reproduced_percent']}% ({r['reproduced_votes']}) |"
        for r in result["reproduction"]
    ]
    lines += [
        "",
        "## 2. Combining a small human sample with judge verdicts",
        "",
        "Each row draws human labels from the real votes, plus 4,000 judge-only comparisons, "
        f"{result['replicates']} times. Target coverage is 95%.",
        "",
        "| Model | Human labels | Coverage, human only | Coverage, combined | Half-width, human only "
        "| Half-width, combined | Labels saved | Error if the judge is used alone |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    lines += [
        f"| {r['model']} | {r['human_labels']} | {r['human_only_coverage']:.1%} "
        f"| {r['combined_coverage']:.1%} | {r['human_only_half_width']:.3f} "
        f"| {r['combined_half_width']:.3f} | {r['labels_saved']:.0%} "
        f"| {100 * r['judge_only_error']:+.1f} points |"
        for r in result["prediction_powered"]
    ]
    lines += [
        "",
        "## 3. Why intervals are computed per prompt",
        "",
        "Simulated votes that share each prompt's difficulty. Target coverage is 95%.",
        "",
        "| Prompts | Cluster-robust coverage | Coverage if votes are treated as independent |",
        "| ---: | ---: | ---: |",
    ]
    lines += [
        f"| {r['prompts']} | {r['cluster_robust_coverage']:.1%} | {r['naive_coverage']:.1%} |"
        for r in result["interval_coverage"]
    ]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate the judge audit.")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--replicates", type=int, default=2000)
    args = parser.parse_args()
    result = {
        "seed": SEED,
        "replicates": args.replicates,
        "reproduction": reproduce(),
        "prediction_powered": ppi_study(args.replicates),
        "interval_coverage": coverage_study(args.replicates),
        "reference_audit": audit_votes(load_reference_votes()).model_dump(mode="json"),
    }
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "judge_audit.json").write_text(json.dumps(result, indent=1) + "\n", "utf-8")
    (args.output / "summary.md").write_text(markdown(result), "utf-8")
    print(markdown(result))


if __name__ == "__main__":
    main()
