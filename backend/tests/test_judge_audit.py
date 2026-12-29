"""Judge audit: published-number reproduction, statistics, input validation and API."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np
import pytest
from dataqual.api.app import create_app
from dataqual.config import Settings
from dataqual.judge import VoteError, audit_votes, load_reference_votes, parse_votes
from dataqual.judge.audit import _holm, prediction_powered_mean
from dataqual.judge.votes import MAX_HUMAN_VOTES_PER_ITEM, reference_votes_csv
from fastapi.testclient import TestClient
from scipy import stats

ROOT = Path(__file__).resolve().parents[2]
HEADER = "item_id,cluster_id,category,model_a,model_b,rater_id,rater_type,verdict,length_a,length_b"


def votes(*rows: str) -> bytes:
    return ("\n".join([HEADER, *rows]) + "\n").encode()


def simulated(judge_accuracy: float, *, raters: int = 4, prompts: int = 60, seed: int = 7) -> bytes:
    """Raters who agree with a hidden preference 80% of the time, and a judge that varies."""
    rng = np.random.default_rng(seed)
    rows = []
    for prompt in range(prompts):
        for pair in range(2):
            truth = "ab"[rng.integers(2)]
            other = "b" if truth == "a" else "a"
            item = f"p{prompt}-{pair},p{prompt},{'x' if prompt % 2 else 'y'},m1,m2"
            verdict = truth if rng.random() < judge_accuracy else other
            rows.append(f"{item},auto,judge,{verdict},10,20")
            for rater in range(raters):
                vote = truth if rng.random() < 0.8 else other
                rows.append(f"{item},r{rater},human,{vote},10,20")
    return votes(*rows)


def test_reproduces_the_published_agreement_table() -> None:
    spec = importlib.util.spec_from_file_location(
        "evaluate_judge_audit", ROOT / "scripts" / "evaluate_judge_audit.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    rows = module.reproduce()
    assert len(rows) == 8
    for row in rows:
        assert row["reproduced_votes"] == row["published_votes"], row
        assert abs(row["reproduced_percent"] - row["published_percent"]) <= 0.5, row


def test_agreement_and_interval_match_a_hand_calculation() -> None:
    # Judge-human agreement per prompt: 2/2, 1/2, 0/1. Human-human pairs: 1/1, 0/1, none.
    table = parse_votes(
        votes(
            "i1,p1,,m1,m2,j,judge,a,,",
            "i1,p1,,m1,m2,r1,human,a,,",
            "i1,p1,,m1,m2,r2,human,a,,",
            "i2,p2,,m1,m2,j,judge,inconsistent,,",
            "i2,p2,,m1,m2,r1,human,tie,,",
            "i2,p2,,m1,m2,r2,human,b,,",
            "i3,p3,,m1,m2,j,judge,b,,",
            "i3,p3,,m1,m2,r1,human,a,,",
        )
    )
    result = audit_votes(table).agreement
    assert result.judge_human.value == pytest.approx(3 / 5)
    assert result.human_human and result.human_human.value == pytest.approx(1 / 2)
    residuals = np.array([2 - 0.6 * 2, 1 - 0.6 * 2, 0 - 0.6 * 1]) / 5
    margin = stats.t.ppf(0.975, 2) * np.sqrt(3 / 2 * np.sum(residuals**2))
    assert margin > 0.6
    assert (result.judge_human.lower, result.judge_human.upper) == (0, 1)  # clipped to 0-100%
    assert result.judge_human.clusters == 3


def test_answer_order_in_the_file_does_not_matter() -> None:
    original = audit_votes(load_reference_votes())
    flipped = {"a": "b", "b": "a"}
    lines = reference_votes_csv().decode().splitlines()
    swapped = [lines[0]]
    for line in lines[1:]:
        item, cluster, category, a, b, rater, kind, verdict, len_a, len_b = line.split(",")
        cells = [item, cluster, category, b, a, rater, kind, flipped.get(verdict, verdict)]
        swapped.append(",".join([*cells, len_b, len_a]))
    result = audit_votes(parse_votes("\n".join(swapped).encode()))
    assert result.agreement == original.agreement
    assert result.length == original.length
    assert [row.model for row in result.rankings] == [row.model for row in original.rankings]
    assert result.rankings[0].combined.value == pytest.approx(original.rankings[0].combined.value)


def test_replacement_test_separates_good_and_random_judges() -> None:
    good = audit_votes(parse_votes(simulated(1.0))).replacement
    guessing = audit_votes(parse_votes(simulated(0.5))).replacement
    assert good and guessing
    assert good.raters == guessing.raters == 4
    assert next(row for row in good.results if row.epsilon == 0.10).passed
    assert not any(row.passed for row in guessing.results)
    assert good.advantage_probability > guessing.advantage_probability


def test_combined_estimate_falls_back_to_people_and_corrects_bias() -> None:
    rng = np.random.default_rng(3)
    people = rng.integers(0, 2, 200).astype(float)
    ids = np.arange(200)
    empty = np.array([])
    value, weight, _ = prediction_powered_mean(people, people, empty, ids, empty.astype(int), 200)
    assert (value, weight) == (pytest.approx(people.mean()), 0.0)

    # A judge that is always 0.2 too generous adds precision without shifting the result.
    extra = rng.integers(0, 2, 5000).astype(float)
    value, weight, influence = prediction_powered_mean(
        people, people + 0.2, extra + 0.2, ids, np.arange(200, 5200), 5200
    )
    assert weight > 0.9
    assert abs(value - extra.mean()) < 0.02
    assert np.sum(influence**2) < 0.1 * np.var(people) / 200


def test_planning_figures_and_routing_are_consistent() -> None:
    result = audit_votes(load_reference_votes())
    assert result.routing
    assert result.routing.curve[0].routed == pytest.approx(result.routing.judge_only)
    assert result.routing.curve[-1].routed == pytest.approx(result.routing.human_only)
    for row in result.rankings:
        assert row.covariance**2 <= row.human_variance * row.judge_variance + 1e-12
        assert 0 <= row.judge_weight <= 1
        assert row.combined.lower is not None and row.combined.upper is not None
        assert row.combined.lower <= row.combined.value <= row.combined.upper


def test_holm_adjustment() -> None:
    assert _holm([0.01, None, 0.04, 0.03]) == pytest.approx([0.03, None, 0.06, 0.06])


def test_small_files_say_what_is_missing() -> None:
    table = parse_votes(votes("i1,,,m1,m2,j,judge,a,,", "i1,,,m1,m2,r1,human,a,,"))
    result = audit_votes(table)
    assert result.agreement.human_human is None
    assert result.agreement.judge_human.lower is None
    assert result.replacement is None and result.routing is None and result.position is None
    text = " ".join(result.warnings)
    assert "no human baseline" in text and "independent prompts" in text and "swapped" in text


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"\xff\xfe\x00", "UTF-8"),
        (b"item_id,verdict\n1,a\n", "Missing column"),
        ((HEADER + ",verdict\n").encode(), "unique"),
        (votes(), "no votes"),
        (votes("i1,,,m1,m2,,human,a,,"), "must not be empty"),
        (votes(f"i1,,,m1,m2,{'r' * 201},human,a,,"), "at most 200"),
        (votes("i1,,,m1,m2,r1,human,maybe,,"), "verdict must be"),
        (votes("i1,,,m1,m2,r1,robot,a,,"), "rater_type"),
        (votes("i1,,,m1,m2,r1,human,inconsistent,,"), "only a judge"),
        (votes("i1,,,m1,m1,r1,human,a,,"), "must differ"),
        (votes("i1,,,m1,m2,r1,human,a,long,"), "must be a number"),
        (votes("i1,,,m1,m2,r1,human,a,nan,"), "must be between"),
        (votes("i1,,,m1,m2,r1,human,a,,", "i1,,,m2,m1,r2,human,a,,"), "different models"),
        (votes("i1,,,m1,m2,j,judge,a,,", "i1,,,m1,m2,j,judge,b,,"), "two verdicts"),
        (
            votes(*[f"i1,,,m1,m2,r{n},human,a,," for n in range(MAX_HUMAN_VOTES_PER_ITEM + 1)]),
            "more than",
        ),
    ],
)
def test_bad_files_are_rejected_with_a_reason(content: bytes, message: str) -> None:
    with pytest.raises(VoteError, match=message):
        parse_votes(content)


def test_row_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("dataqual.judge.votes.MAX_ROWS", 1)
    with pytest.raises(VoteError, match="At most 1 votes"):
        parse_votes(votes("i1,,,m1,m2,r1,human,a,,", "i2,,,m1,m2,r1,human,a,,"))


def test_audit_needs_a_judge_people_and_overlap() -> None:
    with pytest.raises(VoteError, match="No judge votes"):
        audit_votes(parse_votes(votes("i1,,,m1,m2,r1,human,a,,")))
    with pytest.raises(VoteError, match="both a judge verdict and a human vote"):
        audit_votes(parse_votes(votes("i1,,,m1,m2,j,judge,a,,")))
    with pytest.raises(VoteError, match="not in this file"):
        audit_votes(load_reference_votes(), "someone else")


@pytest.fixture(scope="module")
def client(tmp_path_factory: pytest.TempPathFactory) -> TestClient:
    root = tmp_path_factory.mktemp("judge-api")
    return TestClient(create_app(Settings(data_root=root, max_upload_bytes=2_000_000)))


def test_api_reference_and_upload_agree(client: TestClient) -> None:
    reference = client.get("/api/v1/judge-audit/reference")
    example = client.get("/api/v1/judge-audit/reference/votes.csv")
    assert reference.status_code == example.status_code == 200
    uploaded = client.post("/api/v1/judge-audit", files={"file": ("v.csv", example.content)})
    assert uploaded.status_code == 200
    assert uploaded.json() == reference.json()
    assert client.get("/api/v1/datasets").json() == []  # nothing is stored


def test_api_selects_a_judge_and_reports_errors(client: TestClient) -> None:
    second = [
        f"i{n},,,m1,m2,{rater},{kind},a,,"
        for n in range(3)
        for rater, kind in [("j1", "judge"), ("j2", "judge"), ("r1", "human")]
    ]
    files = {"file": ("v.csv", votes(*second))}
    result = client.post("/api/v1/judge-audit", files=files, data={"judge": "j2"}).json()
    assert result["judge"] == "j2" and result["judges"] == ["j1", "j2"]

    rejected = client.post("/api/v1/judge-audit", files={"file": ("v.csv", b"nope\n")})
    assert rejected.status_code == 422
    assert "Missing column" in rejected.json()["error"]["message"]
    too_big = client.post("/api/v1/judge-audit", files={"file": ("v.csv", b"x" * 2_000_001)})
    assert too_big.status_code == 413


def _unanimous(prompts: int, verdict: str = "a") -> bytes:
    lines = ["item_id,category,model_a,model_b,rater_id,rater_type,verdict"]
    for category in ("x", "y"):
        for index in range(prompts):
            base = f"{category}{index},{category},m1,m2"
            lines += [f"{base},r1,human,a", f"{base},r2,human,a", f"{base},j,judge,{verdict}"]
    return "\n".join(lines).encode()


@pytest.mark.parametrize("prompts", [5, 10])
def test_a_few_unanimous_votes_do_not_prove_that_the_judge_can_label(prompts: int) -> None:
    row = audit_votes(parse_votes(_unanimous(prompts))).categories[0]
    gap = row.agreement.difference
    assert gap is not None and gap.lower is not None and gap.upper is not None
    assert gap.value == 0
    assert gap.lower < -0.10 < 0.10 < gap.upper
    assert row.recommendation == "collect_more"
    judge = row.agreement.judge_human
    assert judge.lower is not None and judge.lower < 0.95


def test_many_unanimous_votes_are_enough() -> None:
    assert audit_votes(parse_votes(_unanimous(60))).categories[0].recommendation == (
        "judge_comparable"
    )
    assert audit_votes(parse_votes(_unanimous(60, "b"))).categories[0].recommendation == (
        "keep_humans"
    )


def test_a_model_that_always_wins_gets_no_zero_width_interval() -> None:
    ranking = audit_votes(parse_votes(_unanimous(5))).rankings[0]
    assert ranking.human.value == 1
    assert ranking.human.lower is None and ranking.human.upper is None


def test_files_from_two_raters_can_be_joined() -> None:
    def export(rater: str, choice: str) -> str:
        return (
            "item_id,model_a,model_b,rater_id,rater_type,verdict\n"
            f"i1,A,B,{rater},human,{choice}\ni1,A,B,Answer key,judge,a\n"
        )

    table = parse_votes(f"{export('r1', 'a')}\n\ufeff{export('r2', 'b')}".encode())
    assert table.rows == 3
    assert table.items[0].human == [("r1", "a"), ("r2", "b")]
    assert table.items[0].judge == {"Answer key": "a"}
    audit = audit_votes(table)
    assert audit.agreement.human_human is not None
    assert audit.agreement.human_human.value == 0


def test_conflicting_judge_verdicts_are_still_rejected() -> None:
    text = (
        "item_id,model_a,model_b,rater_id,rater_type,verdict\n"
        "i1,A,B,r1,human,a\ni1,A,B,j,judge,a\ni1,A,B,j,judge,b\n"
    )
    with pytest.raises(VoteError, match="two verdicts"):
        parse_votes(text.encode())
