"""Scores candidates with small gradient boosted trees and turns scores into confidence.

One binary model per field answers "is this printed value the one?". The trees are trained with
scikit-learn (evaluation/train.py) and stored as plain JSON, so the service needs neither
scikit-learn nor a pickle that breaks on the next version bump. Scoring a page takes a few ms.
"""

from __future__ import annotations

import gzip
import json
import math
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
from itertools import product
from pathlib import Path

import numpy as np

from . import labels
from .candidates import AMOUNT_FIELDS, Candidate, Context

MODEL_PATH = Path(__file__).parent.parent / "models" / "ranker.json.gz"
CONSISTENCY_BONUS = 1.0


@dataclass
class Choice:
    candidate: Candidate
    score: float  # raw probability from the trees
    confidence: float  # calibrated chance that this is the right value
    runner_up: Candidate | None = None


class Trees:
    def __init__(self, spec: dict):
        self.base = spec["base"]
        self.trees = [tuple(np.asarray(a) for a in t) for t in spec["trees"]]

    def predict(self, x: np.ndarray) -> np.ndarray:
        out = np.full(len(x), self.base)
        rows = np.arange(len(x))
        for feature, threshold, left, right, value in self.trees:
            at = np.zeros(len(x), dtype=int)
            live = left[at] >= 0
            while live.any():
                go_left = x[rows, feature[at]] <= threshold[at]
                step = np.where(go_left, left[at], right[at])
                at = np.where(live, step, at)
                live = left[at] >= 0
            out += value[at]
        return 1 / (1 + np.exp(-out))


class Ranker:
    def __init__(self, spec: dict):
        self.version = spec["version"]
        self.models = {kind: {f: Trees(m) for f, m in fields.items()} for kind, fields in spec["fields"].items()}
        self.calibration = spec["calibration"]

    def score(self, field: str, cands: list[Candidate], kind: str = "invoice") -> np.ndarray:
        """Till receipts have models of their own for the fields we have real labels for. With one
        model for both, whatever helped receipts hurt invoices."""
        if not cands:
            return np.zeros(0)
        model = self.models.get(kind, {}).get(field) or self.models["invoice"][field]
        return model.predict(np.asarray([c.features for c in cands], dtype=float))

    def confidence(self, field: str, first: float, second: float, kind: str = "invoice") -> float:
        table = self.calibration.get("receipt" if kind == "receipt" else "invoice", {})
        a, b, c = table.get(field) or self.calibration.get("invoice", {}).get(field) or (1.0, 0.0, 0.0)
        z = a * _logit(first) + b * (_logit(first) - _logit(second)) + c
        return 1 / (1 + math.exp(-z))

    def pick(self, field: str, cands: list[Candidate], kind: str = "invoice") -> Choice | None:
        ranked = _by_value(cands, self.score(field, cands, kind))
        return self._choice(field, ranked, 0, kind) if ranked else None

    def pick_amounts(self, ctx: Context) -> dict[str, Choice]:
        """Choose subtotal, tax and total together.

        A combination that adds up gets a small push, enough to settle a near tie and too small
        to override a clear label. An invoice whose own arithmetic is wrong must come through
        with its wrong figures intact, or validation would have nothing to catch.
        """
        cands = ctx.amounts
        if any(c.value > 0 for c in cands) and "credit" not in ctx.folded[:400]:
            # a card payment printed as -99.80 is not the total
            cands = [c for c in cands if c.value >= 0]
        ranked = {f: _by_value(cands, self.score(f, cands, ctx.kind))[:4] for f in AMOUNT_FIELDS}
        if not any(ranked.values()):
            return {}
        options = {f: [(i, c, s) for i, (c, s) in enumerate(r) if s >= 0.05 or i == 0] for f, r in ranked.items()}
        printed = Counter(c.value for c in cands)
        best, best_score = None, -math.inf
        for combo in product(*(options[f] or [None] for f in AMOUNT_FIELDS)):
            picked = [o for o in combo if o]
            total = sum(math.log(max(o[2], 1e-6)) for o in picked)
            uses = Counter(o[1].value for o in picked if o[2] >= 0.3)
            if any(n > printed[v] for v, n in uses.items()):
                total -= 3  # a figure printed once cannot be two fields
            if all(combo):
                sub, tax, tot = (o[1].value for o in combo)
                plausible = all(o[2] >= 0.5 * options[f][0][2] for f, o in zip(AMOUNT_FIELDS, combo))
                if tax and plausible and sub + tax == tot:
                    total += CONSISTENCY_BONUS
            if total > best_score:
                best, best_score = combo, total
        out = {f: self._choice(f, ranked[f], o[0], ctx.kind) for f, o in zip(AMOUNT_FIELDS, best) if o}
        self._prefer_rounded(ctx, out, ranked["total"])
        return out

    def _prefer_rounded(self, ctx: Context, out: dict[str, Choice], ranked) -> None:
        """Cash receipts print 88.97, a rounding line of -0.02 and then 88.95. What is owed is
        the last one, and it has to be printed to be chosen."""
        if "total" not in out:
            return
        at = labels.NAMES.index("rounding")
        shifts = {c.value for c in ctx.amounts if c.features[at] >= 0.45 and 0 < abs(c.value) < Decimal("0.5")}
        chosen = out["total"]
        for c, score in ranked:
            shift = abs(c.value - chosen.candidate.value)
            if (
                shift in {abs(x) for x in shifts}
                and (c.value * 20) % 1 == 0
                and (c.page, c.line) > (chosen.candidate.page, chosen.candidate.line)
            ):
                # the two figures back each other up, so neither counts as a rival of the other
                rest = [s for x, s in ranked if x.value not in (c.value, chosen.candidate.value)]
                out["total"] = Choice(
                    c, score, self.confidence("total", max(score, chosen.score), rest[0] if rest else 0.001), chosen.candidate
                )
                return

    def _choice(self, field: str, ranked, at: int, kind: str) -> Choice:
        cand, score = ranked[at]
        other = rival(ranked, at)
        return Choice(cand, score, self.confidence(field, score, other[1] if other else 0.001, kind), other[0] if other else None)


def rival(ranked, at: int = 0):
    """The best candidate that contradicts the chosen one. "Oakfield" and "Oakfield Trading Ltd"
    at the same spot are two lengths of one answer, not two answers."""
    chosen = ranked[at][0]
    for i, (c, s) in enumerate(ranked):
        nested = isinstance(c.value, str) and c.page == chosen.page and (c.value in chosen.value or chosen.value in c.value)
        if i != at and not (nested and abs(c.line - chosen.line) <= 2):
            return c, s
    return None


def _by_value(cands: list[Candidate], scores) -> list[tuple[Candidate, float]]:
    """Best scoring candidate for each distinct value, strongest first."""
    best: dict = {}
    for c, s in zip(cands, scores):
        key = c.value.casefold() if isinstance(c.value, str) else c.value
        if key not in best or s > best[key][1]:
            best[key] = (c, float(s))
    return sorted(best.values(), key=lambda t: -t[1])


def _logit(p: float) -> float:
    p = min(max(p, 1e-4), 1 - 1e-4)
    return math.log(p / (1 - p))


@lru_cache
def ranker() -> Ranker:
    with gzip.open(MODEL_PATH, "rt") as f:
        return Ranker(json.load(f))
