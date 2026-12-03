"""Select an eligible route using an operator's current quotes and measured performance."""

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class ModelQuote:
    model_id: str
    method: str
    price_usd: Decimal
    quality: float
    latency_seconds: float
    supports_native_audio: bool = False
    available: bool = True

    def __post_init__(self):
        import math

        if not self.price_usd.is_finite() or self.price_usd < 0:
            raise ValueError("Expected a finite, nonnegative quote")
        if not (0 <= self.quality <= 1 and math.isfinite(self.latency_seconds) and self.latency_seconds >= 0):
            raise ValueError("Invalid benchmark measurement")


def select_route(
    quotes: list[ModelQuote],
    *,
    method: str,
    budget_usd: Decimal,
    min_quality: float,
    native_audio: bool = False,
    quality_weight: float = 0.65,
) -> ModelQuote:
    if (
        not budget_usd.is_finite()
        or budget_usd < 0
        or not (0 <= quality_weight <= 1 and 0 <= min_quality <= 1)
    ):
        raise ValueError("Invalid routing constraints")
    feasible = [
        q
        for q in quotes
        if q.available
        and q.method == method
        and q.price_usd <= budget_usd
        and q.quality >= min_quality
        and (not native_audio or q.supports_native_audio)
    ]
    if not feasible:
        raise ValueError("No available quoted model meets the scene requirements within budget")
    max_latency = max(1, max(q.latency_seconds for q in feasible))
    max_cost = max(Decimal("0.000001"), max(q.price_usd for q in feasible))

    def rank(q: ModelQuote):
        penalty = float(q.price_usd / max_cost) * 0.75 + q.latency_seconds / max_latency * 0.25
        return (
            -quality_weight * q.quality + (1 - quality_weight) * penalty,
            q.price_usd,
            q.model_id,
        )

    return min(feasible, key=rank)
