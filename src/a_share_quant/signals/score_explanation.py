"""Machine-readable contributions to a cross-sectional research score."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from math import isfinite


@dataclass(frozen=True)
class FactorContribution:
    name: str
    raw: float | None
    weight: float
    score: float | None
    contribution: float

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise ValueError("factor name is required")
        if any(value is not None and not isfinite(value)
               for value in (self.raw, self.weight, self.score, self.contribution)):
            raise ValueError("factor evidence must be finite")
        if not 0 <= self.weight <= 1 or not 0 <= self.contribution <= 100:
            raise ValueError("factor weight or contribution out of range")
        if self.score is not None and not 0 <= self.score <= 100:
            raise ValueError("factor score out of range")


@dataclass(frozen=True)
class ScoreExplanation:
    method: str
    population: int
    population_rank: int
    factors: tuple[FactorContribution, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.method, str) or not self.method:
            raise ValueError("score method is required")
        if (type(self.population) is not int or type(self.population_rank) is not int
                or not 1 <= self.population_rank <= self.population):
            raise ValueError("invalid cross-sectional population or rank")
        if not self.factors or not all(isinstance(factor, FactorContribution)
                                       for factor in self.factors):
            raise ValueError("factor evidence is required")
        if len({factor.name for factor in self.factors}) != len(self.factors):
            raise ValueError("score factors must be unique")

    def to_dict(self) -> dict:
        output = asdict(self)
        output["factors"] = list(output["factors"])
        return output

    @classmethod
    def from_dict(cls, row: dict) -> ScoreExplanation:
        fields = {"method", "population", "population_rank", "factors"}
        if not isinstance(row, dict) or set(row) != fields:
            raise ValueError("invalid score evidence")
        if not isinstance(row["factors"], list):
            raise ValueError("invalid score factors")
        return cls(
            row["method"], row["population"], row["population_rank"],
            tuple(FactorContribution(**factor) for factor in row["factors"]),
        )


def build_explanation(
    method: str, population: int, rank: int, raw: dict[str, float],
    scores: dict[str, float], weights: dict[str, float],
) -> ScoreExplanation:
    def finite_or_none(value: float | None) -> float | None:
        return float(value) if value is not None and isfinite(value) else None

    available = {name: finite_or_none(scores.get(name)) for name in weights}
    total_weight = sum(weight for name, weight in weights.items() if available[name] is not None)
    if total_weight <= 0:
        raise ValueError("at least one weighted score is required")
    factors = tuple(
        FactorContribution(
            name=name, raw=finite_or_none(raw.get(name)), weight=weight,
            score=available[name], contribution=(available[name] or 0) * weight / total_weight,
        ) for name, weight in weights.items()
    )
    return ScoreExplanation(method, population, rank, factors)
