"""Audit an automated judge against human raters on pairwise preference votes.

Every interval is cluster-robust: votes on the same prompt are not independent, so variance is
computed from per-prompt totals (linearised ratio estimator, small-sample correction, Student t
with clusters - 1 degrees of freedom). Methods and references: docs/JUDGE_AUDIT.md.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from itertools import combinations, permutations
from typing import Literal

import numpy as np
from pydantic import BaseModel
from scipy import stats

from dataqual.judge.votes import Item, Verdict, VoteError, VoteTable

AUDIT_VERSION = "judge-audit-1.0.0"
CONFIDENCE = 0.95
MARGIN = 0.10  # A judge within 10 points of human-human agreement counts as comparable.
EPSILONS = (0.0, 0.10, 0.15, 0.20)
MIN_ITEMS_PER_RATER = 30
MIN_OTHER_RATERS = 2
ROUTING_FOLDS = 5
ROUTING_SHRINKAGE = 20.0
MIN_CLUSTERS = 5
MAX_MODELS = 40
PLANNED_HUMAN_SHARE = 0.20


class Estimate(BaseModel):
    value: float
    lower: float | None
    upper: float | None
    n: int
    clusters: int


class Agreement(BaseModel):
    judge_human: Estimate
    human_human: Estimate | None
    difference: Estimate | None


class CategoryResult(BaseModel):
    category: str
    agreement: Agreement
    inconsistent_rate: float
    adjusted_p: float | None
    recommendation: Literal["judge_comparable", "keep_humans", "collect_more"]


class PositionResult(BaseModel):
    inconsistent: Estimate
    agreement_consistent: Estimate
    agreement_inconsistent: Estimate


class LengthResult(BaseModel):
    judge_prefers_longer: Estimate
    human_prefers_longer: Estimate
    difference: Estimate


class ReplacementAtEpsilon(BaseModel):
    epsilon: float
    winning_rate: float
    passed: bool


class ReplacementTest(BaseModel):
    raters: int
    advantage_probability: float
    results: list[ReplacementAtEpsilon]


class ModelRanking(BaseModel):
    model: str
    human: Estimate
    judge: Estimate
    combined: Estimate
    judge_minus_human: Estimate
    judge_weight: float
    label_saving: float
    human_variance: float
    judge_variance: float
    covariance: float
    judged_items: int


class RoutingPoint(BaseModel):
    human_share: float
    routed: float
    random: float


class RoutingResult(BaseModel):
    items: int
    judge_only: float
    human_only: float
    curve: list[RoutingPoint]
    planned_share: float
    gain_over_judge: Estimate


class JudgeAudit(BaseModel):
    audit_version: str
    judge: str
    judges: list[str]
    votes: int
    human_votes: int
    human_raters: int
    items_judged: int
    items_compared: int
    prompts: int
    agreement: Agreement
    agreement_without_ties: Agreement
    categories: list[CategoryResult]
    position: PositionResult | None
    length: LengthResult | None
    replacement: ReplacementTest | None
    rankings: list[ModelRanking]
    routing: RoutingResult | None
    warnings: list[str]


def _collapse(verdict: Verdict) -> Verdict:
    """A judge that changes its answer when the order is swapped has not picked a winner."""
    return "tie" if verdict == "inconsistent" else verdict


class _Ratio:
    """Successes over trials, accumulated per cluster."""

    def __init__(self, order: dict[str, int]) -> None:
        self.order = order
        self.hits = np.zeros(len(order))
        self.trials = np.zeros(len(order))

    def add(self, cluster: str, hit: float, weight: float = 1.0) -> None:
        index = self.order[cluster]
        self.hits[index] += hit * weight
        self.trials[index] += weight

    @property
    def total(self) -> float:
        return float(self.trials.sum())

    @property
    def value(self) -> float:
        return float(self.hits.sum() / self.total)

    @property
    def active(self) -> np.ndarray:
        return self.trials > 0

    @property
    def influence(self) -> np.ndarray:
        return (self.hits - self.value * self.trials) / self.total

    def softened(self, hits: tuple[float, float]) -> tuple[float, np.ndarray]:
        """Value and influence after adding two imaginary single votes with these outcomes.

        A handful of votes that all agree has no observed spread, which would otherwise read as
        certainty (Agresti and Caffo, 2000). With many votes the effect disappears.
        """
        all_hits, trials = np.append(self.hits, hits), np.append(self.trials, (1.0, 1.0))
        value = float(all_hits.sum() / trials.sum())
        return value, (all_hits - value * trials) / trials.sum()

    def estimate(self) -> Estimate:
        return _estimate(
            self.value,
            self.influence,
            int(self.active.sum()),
            round(self.total),
            (0, 1),
            self.softened((1, 0)),
        )


def _standard_error(influence: np.ndarray, clusters: int) -> float:
    return float(np.sqrt(clusters / (clusters - 1) * np.sum(influence**2)))


def _estimate(
    value: float,
    influence: np.ndarray,
    clusters: int,
    n: int,
    bounds: tuple[float, float],
    softened: tuple[float, np.ndarray] | None = None,
) -> Estimate:
    """The interval also covers the softened one. No observed spread at all gives no interval."""
    lower = upper = None
    versions = [(value, influence)] if softened is None else [(value, influence), softened]
    if clusters >= 2 and np.any(np.abs(versions[-1][1]) > 1e-12):
        t_value = float(stats.t.ppf((1 + CONFIDENCE) / 2, clusters - 1))
        spreads = [(centre, t_value * _standard_error(part, clusters)) for centre, part in versions]
        lower = max(bounds[0], min(centre - spread for centre, spread in spreads))
        upper = min(bounds[1], max(centre + spread for centre, spread in spreads))
    return Estimate(value=value, lower=lower, upper=upper, n=n, clusters=clusters)


def _difference(first: _Ratio, second: _Ratio) -> tuple[Estimate, float]:
    """Paired by cluster, so prompts that are hard for everyone cancel out."""
    influence = first.influence - second.influence
    clusters = int((first.active | second.active).sum())
    value = first.value - second.value
    (soft_first, first_part), (soft_second, second_part) = (
        first.softened((1, 0)),
        second.softened((0, 1)),
    )
    softened = (soft_first - soft_second, first_part - second_part)
    estimate = _estimate(
        value, influence, clusters, round(min(first.total, second.total)), (-1, 1), softened
    )
    p_value = 1.0
    if clusters >= 2:
        # The larger of the two p-values, so that a few unanimous votes cannot look conclusive.
        p_value = max(
            float(2 * stats.t.sf(abs(centre) / error, clusters - 1))
            if (error := _standard_error(part, clusters)) > 0
            else float(centre == 0)
            for centre, part in ((value, influence), softened)
        )
    return estimate, p_value


def _agreement(
    items: Iterable[Item], judge: str, order: dict[str, int], *, ties: bool = True
) -> tuple[Agreement, float | None] | None:
    judge_human, human_human = _Ratio(order), _Ratio(order)
    for item in items:
        verdict = _collapse(item.judge[judge])
        for _, vote in item.human:
            if ties or "tie" not in (vote, verdict):
                judge_human.add(item.cluster, vote == verdict)
        for (rater_a, vote_a), (rater_b, vote_b) in combinations(item.human, 2):
            if rater_a != rater_b and (ties or "tie" not in (vote_a, vote_b)):
                human_human.add(item.cluster, vote_a == vote_b)
    if not judge_human.total:
        return None
    if not human_human.total:
        return Agreement(
            judge_human=judge_human.estimate(), human_human=None, difference=None
        ), None
    difference, p_value = _difference(judge_human, human_human)
    return Agreement(
        judge_human=judge_human.estimate(),
        human_human=human_human.estimate(),
        difference=difference,
    ), p_value


def _holm(p_values: Sequence[float | None]) -> list[float | None]:
    """Holm step-down adjustment, because checking many categories invites false alarms."""
    known = sorted((p, i) for i, p in enumerate(p_values) if p is not None)
    adjusted: list[float | None] = [None] * len(p_values)
    running = 0.0
    for rank, (p, index) in enumerate(known):
        running = max(running, min(1.0, (len(known) - rank) * p))
        adjusted[index] = running
    return adjusted


def _categories(items: list[Item], judge: str, order: dict[str, int]) -> list[CategoryResult]:
    groups: dict[str, list[Item]] = defaultdict(list)
    for item in items:
        groups[item.category].append(item)
    if len(groups) < 2:
        return []
    computed = [
        (name, group, result)
        for name, group in groups.items()
        if (result := _agreement(group, judge, order)) is not None
    ]
    adjusted = _holm([result[1] for _, _, result in computed])
    rows = []
    for (name, group, (agreement, _)), p_value in zip(computed, adjusted, strict=True):
        gap = agreement.difference
        recommendation: Literal["judge_comparable", "keep_humans", "collect_more"] = "collect_more"
        if gap is not None and gap.clusters >= MIN_CLUSTERS and gap.lower is not None:
            if p_value is not None and p_value < 1 - CONFIDENCE and gap.value < 0:
                recommendation = "keep_humans"
            elif gap.lower > -MARGIN:
                recommendation = "judge_comparable"
        rows.append(
            CategoryResult(
                category=name,
                agreement=agreement,
                inconsistent_rate=float(
                    np.mean([item.judge[judge] == "inconsistent" for item in group])
                ),
                adjusted_p=p_value,
                recommendation=recommendation,
            )
        )
    return sorted(
        rows, key=lambda row: row.agreement.difference.value if row.agreement.difference else 0.0
    )


def _position(
    judged: list[Item], compared: list[Item], judge: str, order: dict[str, int]
) -> PositionResult | None:
    rate, consistent, inconsistent = _Ratio(order), _Ratio(order), _Ratio(order)
    for item in judged:
        rate.add(item.cluster, item.judge[judge] == "inconsistent")
    for item in compared:
        verdict = item.judge[judge]
        target = inconsistent if verdict == "inconsistent" else consistent
        for _, vote in item.human:
            target.add(item.cluster, vote == _collapse(verdict))
    if not consistent.total or not inconsistent.total:
        return None
    return PositionResult(
        inconsistent=rate.estimate(),
        agreement_consistent=consistent.estimate(),
        agreement_inconsistent=inconsistent.estimate(),
    )


def _length(items: list[Item], judge: str, order: dict[str, int]) -> LengthResult | None:
    """Same comparisons on both sides, so better answers simply being longer cancels out."""
    by_judge, by_human = _Ratio(order), _Ratio(order)
    for item in items:
        verdict = _collapse(item.judge[judge])
        if item.length_a is None or item.length_b is None or item.length_a == item.length_b:
            continue
        longer = "a" if item.length_a > item.length_b else "b"
        for _, vote in item.human:
            if "tie" not in (vote, verdict):
                by_judge.add(item.cluster, verdict == longer)
                by_human.add(item.cluster, vote == longer)
    if by_judge.total < MIN_ITEMS_PER_RATER:
        return None
    return LengthResult(
        judge_prefers_longer=by_judge.estimate(),
        human_prefers_longer=by_human.estimate(),
        difference=_difference(by_judge, by_human)[0],
    )


def _replacement(items: list[Item], judge: str) -> ReplacementTest | None:
    """The alternative annotator test (Calderon, Reichart and Dror, ACL 2025)."""
    wins: dict[str, list[tuple[bool, bool]]] = defaultdict(list)
    for item in items:
        votes = dict(item.human)
        if len(votes) < MIN_OTHER_RATERS + 1:
            continue
        verdict = _collapse(item.judge[judge])
        for rater, vote in votes.items():
            others = [other for name, other in votes.items() if name != rater]
            judge_score = sum(other == verdict for other in others)
            rater_score = sum(other == vote for other in others)
            wins[rater].append((judge_score >= rater_score, rater_score >= judge_score))
    arrays = [
        np.array(rows, dtype=float) for rows in wins.values() if len(rows) >= MIN_ITEMS_PER_RATER
    ]
    if len(arrays) < 3:
        return None
    results = []
    for epsilon in EPSILONS:
        p_values = []
        for rows in arrays:
            gap = rows[:, 1] - rows[:, 0]
            error = float(gap.std(ddof=1)) / np.sqrt(len(gap))
            shift = float(gap.mean()) - epsilon
            p_values.append(
                float(stats.t.cdf(shift / error, len(gap) - 1)) if error > 0 else float(shift >= 0)
            )
        # Benjamini-Yekutieli: the raters share items, so their tests are dependent.
        rejected = stats.false_discovery_control(p_values, method="by") <= 0.05
        rate = float(np.mean(rejected))
        results.append(ReplacementAtEpsilon(epsilon=epsilon, winning_rate=rate, passed=rate >= 0.5))
    return ReplacementTest(
        raters=len(arrays),
        advantage_probability=float(np.mean([rows[:, 0].mean() for rows in arrays])),
        results=results,
    )


def _score(verdict: Verdict, side: Literal["a", "b"]) -> float:
    return 0.5 if verdict in ("tie", "inconsistent") else float(verdict == side)


def prediction_powered_mean(
    human: np.ndarray,
    judge_on_human: np.ndarray,
    judge_only: np.ndarray,
    human_cluster: np.ndarray,
    judge_cluster: np.ndarray,
    clusters: int,
) -> tuple[float, float, np.ndarray]:
    """Power-tuned prediction-powered mean (PPI++) with cluster-robust influence values.

    Returns the estimate, the weight given to the judge, and per-cluster influence values. The
    weight minimises the cluster-robust variance, so it is zero when the judge does not help.
    """
    n, big_n = len(human), len(judge_only)
    base = np.bincount(human_cluster, (human - human.mean()) / n, minlength=clusters)
    if big_n == 0:
        return float(human.mean()), 0.0, base
    correction = np.bincount(
        judge_cluster, (judge_only - judge_only.mean()) / big_n, minlength=clusters
    ) - np.bincount(human_cluster, (judge_on_human - judge_on_human.mean()) / n, minlength=clusters)
    power = float(np.sum(correction**2))
    weight = float(np.clip(-np.sum(base * correction) / power, 0.0, 1.0)) if power > 0 else 0.0
    value = float(human.mean() + weight * (judge_only.mean() - judge_on_human.mean()))
    return value, weight, base + weight * correction


def _rankings(judged: list[Item], judge: str, order: dict[str, int]) -> list[ModelRanking]:
    rows = []
    for model in sorted({name for item in judged for name in (item.model_a, item.model_b)}):
        labelled, unlabelled = [], []
        for item in judged:
            if model not in (item.model_a, item.model_b):
                continue
            side: Literal["a", "b"] = "a" if item.model_a == model else "b"
            machine = _score(item.judge[judge], side)
            if item.human:
                people = float(np.mean([_score(vote, side) for _, vote in item.human]))
                labelled.append((order[item.cluster], people, machine))
            else:
                unlabelled.append((order[item.cluster], machine))
        if len(labelled) < 2:
            continue
        cluster, people_scores, machine_scores = (
            np.array(column) for column in zip(*labelled, strict=True)
        )
        extra = np.array(unlabelled, dtype=float).reshape(-1, 2)
        everyone = np.concatenate([machine_scores, extra[:, 1]])
        all_clusters = np.concatenate([cluster, extra[:, 0]]).astype(int)
        size = len(order)
        value, weight, influence = prediction_powered_mean(
            people_scores, machine_scores, extra[:, 1], cluster, extra[:, 0].astype(int), size
        )
        gap = machine_scores - people_scores
        base = np.bincount(
            cluster, (people_scores - people_scores.mean()) / len(people_scores), minlength=size
        )
        machine_influence = np.bincount(
            all_clusters, (everyone - everyone.mean()) / len(everyone), minlength=size
        )
        human_clusters, judge_clusters = len(set(cluster)), len(set(all_clusters))
        base_power = float(np.sum(base**2))
        covariance = np.cov(people_scores, machine_scores)
        rows.append(
            ModelRanking(
                model=model,
                human=_estimate(
                    float(people_scores.mean()), base, human_clusters, len(labelled), (0, 1)
                ),
                judge=_estimate(
                    float(everyone.mean()), machine_influence, judge_clusters, len(everyone), (0, 1)
                ),
                combined=_estimate(value, influence, judge_clusters, len(everyone), (0, 1)),
                # Same comparisons on both sides: how far the judge over- or under-rates a model.
                judge_minus_human=_estimate(
                    float(gap.mean()),
                    np.bincount(cluster, (gap - gap.mean()) / len(gap), minlength=size),
                    human_clusters,
                    len(labelled),
                    (-1, 1),
                ),
                judge_weight=weight,
                label_saving=max(0.0, 1 - float(np.sum(influence**2)) / base_power)
                if base_power > 0
                else 0.0,
                human_variance=float(covariance[0, 0]),
                judge_variance=float(covariance[1, 1]),
                covariance=float(covariance[0, 1]),
                judged_items=len(everyone),
            )
        )
    return sorted(rows, key=lambda row: -row.human.value)


def _routing(items: list[Item], judge: str, order: dict[str, int]) -> RoutingResult | None:
    """Send the comparisons where the judge is least reliable to people; let it decide the rest.

    How reliable the judge is per category and verdict type is learned on other prompts (five
    folds), and the result is scored against a second person who was not used for the decision.
    """
    clusters = sorted({item.cluster for item in items})
    fold = {cluster: index % ROUTING_FOLDS for index, cluster in enumerate(clusters)}

    def stratum(item: Item) -> tuple[str, str]:
        verdict = item.judge[judge]
        return item.category, "winner" if verdict in ("a", "b") else verdict

    tests = [item for item in items if len({rater for rater, _ in item.human}) >= 2]
    if len(tests) < 50 or len({item.cluster for item in tests}) < 2 * ROUTING_FOLDS:
        return None

    risk: dict[str, float] = {}
    for held_out in range(ROUTING_FOLDS):
        totals: dict[tuple[str, str], list[float]] = defaultdict(lambda: [0.0, 0.0])
        by_type: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
        for item in items:
            if fold[item.cluster] == held_out:
                continue
            key = stratum(item)
            for _, vote in item.human:
                hit = float(vote == _collapse(item.judge[judge]))
                for bucket in (totals[key], by_type[key[1]], by_type["*"]):
                    bucket[0] += hit
                    bucket[1] += 1
        overall = by_type["*"][0] / max(by_type["*"][1], 1)
        for item in tests:
            if fold[item.cluster] == held_out:
                key = stratum(item)
                kind = by_type[key[1]]
                prior = (kind[0] + ROUTING_SHRINKAGE * overall) / (kind[1] + ROUTING_SHRINKAGE)
                hits, trials = totals[key]
                risk[item.item_id] = (hits + ROUTING_SHRINKAGE * prior) / (
                    trials + ROUTING_SHRINKAGE
                )

    ranked = sorted(tests, key=lambda item: (risk[item.item_id], item.item_id))
    with_judge, with_human = [], []
    for item in ranked:
        verdict = _collapse(item.judge[judge])
        pairs = [
            (first, second)
            for (rater_a, first), (rater_b, second) in permutations(item.human, 2)
            if rater_a != rater_b
        ]
        with_judge.append(float(np.mean([second == verdict for _, second in pairs])))
        with_human.append(float(np.mean([first == second for first, second in pairs])))
    judge_scores, human_scores = np.array(with_judge), np.array(with_human)
    gains = human_scores - judge_scores
    total = len(ranked)
    judge_only, human_only = float(judge_scores.mean()), float(human_scores.mean())
    curve = []
    for step in range(0, 21):
        share = step / 20
        routed = judge_only + float(gains[: round(share * total)].sum()) / total
        curve.append(
            RoutingPoint(
                human_share=share,
                routed=routed,
                random=judge_only + share * (human_only - judge_only),
            )
        )
    # Fixed in advance rather than picked at the top of the curve, which would flatter the result.
    share = PLANNED_HUMAN_SHARE
    cut = round(share * total)
    contribution = np.where(np.arange(total) < cut, gains, 0.0)
    value = float(contribution.mean())
    influence = np.bincount(
        [order[item.cluster] for item in ranked],
        (contribution - value) / total,
        minlength=len(order),
    )
    used = len({item.cluster for item in ranked})
    return RoutingResult(
        items=total,
        judge_only=judge_only,
        human_only=human_only,
        curve=curve,
        planned_share=share,
        gain_over_judge=_estimate(value, influence, used, total, (-1, 1)),
    )


def audit_votes(table: VoteTable, judge: str | None = None) -> JudgeAudit:
    judges = table.judges
    if not judges:
        raise VoteError("No judge votes found. Set rater_type to judge for the automated judge.")
    if judge is not None and judge not in judges:
        raise VoteError(
            f"Judge {judge!r} is not in this file. Available: {', '.join(judges[:10])}."
        )
    chosen = judge or judges[0]
    judged = [item for item in table.items if chosen in item.judge]
    compared = [item for item in judged if item.human]
    if not compared:
        raise VoteError("No comparison has both a judge verdict and a human vote.")
    order = {name: index for index, name in enumerate(sorted({item.cluster for item in judged}))}
    if len({name for item in judged for name in (item.model_a, item.model_b)}) > MAX_MODELS:
        raise VoteError(f"At most {MAX_MODELS} models can be ranked at once.")

    overall = _agreement(compared, chosen, order)
    assert overall is not None
    warnings = list(table.warnings)
    decisive = _agreement(compared, chosen, order, ties=False)
    if len(order) < 30:
        warnings.append(
            f"Only {len(order)} independent prompts: intervals are wide and may be unreliable."
        )
    if overall[0].human_human is None:
        warnings.append(
            "No comparison has two human raters, so there is no human baseline. Collect a second "
            "human vote on some items to learn how much people agree with each other."
        )
    if not any(item.judge[chosen] == "inconsistent" for item in judged):
        warnings.append(
            "No inconsistent verdicts reported, so position bias was not checked. Run the judge "
            "twice with the answers swapped and record a changed answer as inconsistent."
        )
    return JudgeAudit(
        audit_version=AUDIT_VERSION,
        judge=chosen,
        judges=judges,
        votes=table.rows,
        human_votes=sum(len(item.human) for item in compared),
        human_raters=len({rater for item in compared for rater, _ in item.human}),
        items_judged=len(judged),
        items_compared=len(compared),
        prompts=len(order),
        agreement=overall[0],
        agreement_without_ties=(decisive or overall)[0],
        categories=_categories(compared, chosen, order),
        position=_position(judged, compared, chosen, order),
        length=_length(compared, chosen, order),
        replacement=_replacement(compared, chosen),
        rankings=_rankings(judged, chosen, order),
        routing=_routing(compared, chosen, order),
        warnings=warnings,
    )
