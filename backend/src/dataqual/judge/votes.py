"""Pairwise preference votes: one row per rater per comparison."""

from __future__ import annotations

import csv
import io
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache
from importlib import resources
from typing import Literal

Verdict = Literal["a", "b", "tie", "inconsistent"]

REQUIRED = ("item_id", "model_a", "model_b", "rater_id", "rater_type", "verdict")
MAX_ROWS = 50_000
MAX_TEXT = 200
MAX_HUMAN_VOTES_PER_ITEM = 50
_ALIASES: dict[str, Verdict] = {
    "a": "a",
    "model_a": "a",
    "b": "b",
    "model_b": "b",
    "tie": "tie",
    "inconsistent": "inconsistent",
    "tie (inconsistent)": "inconsistent",
}


class VoteError(ValueError):
    """The uploaded votes cannot be audited; the message says what to fix."""


@dataclass
class Item:
    item_id: str
    cluster: str
    category: str
    model_a: str
    model_b: str
    length_a: float | None
    length_b: float | None
    human: list[tuple[str, Verdict]] = field(default_factory=list)
    judge: dict[str, Verdict] = field(default_factory=dict)


@dataclass
class VoteTable:
    items: list[Item]
    rows: int
    warnings: list[str]

    @property
    def judges(self) -> list[str]:
        """Judges, best covered first."""
        counts = Counter(judge for item in self.items for judge in item.judge)
        return sorted(counts, key=lambda name: (-counts[name], name))


def _number(value: str | None, line: int, name: str) -> float | None:
    if value is None or not value.strip():
        return None
    try:
        number = float(value)
    except ValueError:
        raise VoteError(f"Line {line}: {name} must be a number, not {value[:40]!r}.") from None
    if not 0 <= number < 1e9:
        raise VoteError(f"Line {line}: {name} must be between 0 and 1,000,000,000.")
    return number


def parse_votes(content: bytes) -> VoteTable:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise VoteError("The file must be UTF-8 encoded CSV.") from None
    reader = csv.DictReader(io.StringIO(text, newline=""))
    header = [name.strip().lower() for name in reader.fieldnames or []]
    missing = [name for name in REQUIRED if name not in header]
    if missing:
        raise VoteError(f"Missing column(s): {', '.join(missing)}.")
    if len(set(header)) != len(header):
        raise VoteError("Column names must be unique.")
    reader.fieldnames = header

    items: dict[str, Item] = {}
    rows = duplicates = 0
    try:
        for row in reader:
            line = reader.line_num
            # Joined files repeat the header row.
            if [(row.get(name) or "").strip("\ufeff ").lower() for name in header] == header:
                continue
            rows += 1
            if rows > MAX_ROWS:
                raise VoteError(f"At most {MAX_ROWS:,} votes can be audited at once.")
            values = {name: (row.get(name) or "").strip() for name in REQUIRED}
            empty = [name for name, value in values.items() if not value]
            if empty:
                raise VoteError(f"Line {line}: {', '.join(empty)} must not be empty.")
            if any(len(value) > MAX_TEXT for value in values.values()):
                raise VoteError(f"Line {line}: values may have at most {MAX_TEXT} characters.")
            verdict = _ALIASES.get(values["verdict"].lower())
            if verdict is None:
                raise VoteError(
                    f"Line {line}: verdict must be a, b, tie or inconsistent, "
                    f"not {values['verdict'][:40]!r}."
                )
            kind = values["rater_type"].lower()
            if kind not in {"human", "judge"}:
                raise VoteError(f"Line {line}: rater_type must be human or judge.")
            if kind == "human" and verdict == "inconsistent":
                raise VoteError(f"Line {line}: only a judge verdict can be inconsistent.")
            if values["model_a"] == values["model_b"]:
                raise VoteError(f"Line {line}: model_a and model_b must differ.")

            item_id = values["item_id"]
            candidate = Item(
                item_id=item_id,
                cluster=(row.get("cluster_id") or "").strip()[:MAX_TEXT] or item_id,
                category=(row.get("category") or "").strip()[:MAX_TEXT] or "all",
                model_a=values["model_a"],
                model_b=values["model_b"],
                length_a=_number(row.get("length_a"), line, "length_a"),
                length_b=_number(row.get("length_b"), line, "length_b"),
            )
            item = items.setdefault(item_id, candidate)
            if (item.model_a, item.model_b, item.cluster, item.category) != (
                candidate.model_a,
                candidate.model_b,
                candidate.cluster,
                candidate.category,
            ):
                raise VoteError(
                    f"Line {line}: item {item_id!r} appears with different models, cluster or "
                    "category. Every vote on an item must use the same values and A/B order."
                )
            if kind == "judge":
                if item.judge.get(values["rater_id"]) == verdict:
                    # The same verdict again, because several raters' files were joined.
                    rows -= 1
                    continue
                if values["rater_id"] in item.judge:
                    raise VoteError(
                        f"Line {line}: judge {values['rater_id']!r} has two verdicts "
                        f"for {item_id!r}."
                    )
                item.judge[values["rater_id"]] = verdict
            else:
                duplicates += any(rater == values["rater_id"] for rater, _ in item.human)
                item.human.append((values["rater_id"], verdict))
                if len(item.human) > MAX_HUMAN_VOTES_PER_ITEM:
                    raise VoteError(
                        f"Item {item_id!r} has more than {MAX_HUMAN_VOTES_PER_ITEM} human votes."
                    )
    except csv.Error as exc:
        raise VoteError(f"The CSV could not be read: {exc}.") from None

    if not rows:
        raise VoteError("The file has no votes.")
    warnings = []
    if duplicates:
        warnings.append(
            f"{duplicates} repeated vote(s) by the same person on the same item were kept, but "
            "never compared with each other."
        )
    return VoteTable(items=list(items.values()), rows=rows, warnings=warnings)


def reference_votes_csv() -> bytes:
    return resources.files("dataqual.judge").joinpath("data/mt_bench_votes.csv").read_bytes()


@lru_cache(maxsize=1)
def load_reference_votes() -> VoteTable:
    """MT-Bench human judgments and GPT-4 pairwise verdicts (Zheng et al. 2023, CC BY 4.0)."""
    return parse_votes(reference_votes_csv())
