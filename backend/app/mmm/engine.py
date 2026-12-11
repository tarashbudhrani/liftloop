"""MMM engine interface — the contract every MMM implementation speaks.

The product never talks to PyMC-Marketing (or Meridian, or a client's own
model) directly. It talks to this interface:

    prepared weekly data  ->  per-channel estimate + doubt range + diagnostics

That is what makes the baseline swappable: Day 3 ships a PyMC-Marketing
implementation behind this interface; Meridian (geo-level, GPU-recommended)
can replace it later without touching the API, the screens, or the watcher
that will consume these ranges.

Honesty rules baked into the types:
- Every channel estimate carries a credible-interval range. There is no
  field for a bare point estimate without its range.
- Diagnostics (R-hat, ESS, divergences) are part of the result, with a
  plain-language verdict. A bad fit must say so.
- A workspace that cannot be fit (e.g. revenue-only, no spend) raises
  NotFittableError with the reason — never a faked fit.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Optional, Protocol


class NotFittableError(ValueError):
    """The workspace cannot honestly be fit; the message says why."""


@dataclass(frozen=True)
class FitConfig:
    """Sampler + model configuration. Recorded with every model run."""

    draws: int = 1000
    tune: int = 1000
    chains: int = 4
    target_accept: float = 0.90
    random_seed: int = 42
    credible_interval: float = 0.90  # 90% doubt range
    # nutpie (Rust NUTS) samples the same posterior far faster than the
    # default PyMC sampler on this CPU box (measured Day 3: default
    # sampler >25 min/fit and still running; see report).
    nuts_sampler: str = "nutpie"
    yearly_seasonality: int = 2  # Fourier pairs for annual seasonality

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class ChannelEstimate:
    channel: str
    total_spend_usd: float
    # Estimated incremental outcome over the whole fit period.
    estimate_median: float
    estimate_mean: float
    range_low: float  # credible-interval lower bound
    range_high: float  # credible-interval upper bound
    share_of_outcome_median: float  # fraction of total observed outcome
    # Outcome per dollar of spend (signups/$ here; ROAS when outcome is
    # revenue). None when spend is zero — never a fake number.
    outcome_per_dollar_median: Optional[float]
    cost_per_outcome_median: Optional[float]  # $ per incremental outcome

    @property
    def relative_range_width(self) -> float:
        """Range width relative to the estimate — the doubt signal.

        >1 means the plausible range is wider than the estimate itself:
        the model is openly unsure about this channel. This is one of the
        three numbers the Day 6-7 watcher will flag on.
        """
        if self.estimate_median <= 0:
            return float("inf")
        return (self.range_high - self.range_low) / self.estimate_median

    def to_dict(self) -> dict:
        d = asdict(self)
        d["relative_range_width"] = (
            None
            if self.relative_range_width == float("inf")
            else round(self.relative_range_width, 3)
        )
        return d


@dataclass
class Diagnostics:
    max_r_hat: Optional[float]
    min_ess_bulk: Optional[float]
    divergences: int
    verdict: str  # "converged" | "warning" | "poor"
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def diagnostics_verdict(
    max_r_hat: Optional[float], min_ess: Optional[float], divergences: int
) -> tuple[str, list[str]]:
    """Plain-language convergence verdict. Thresholds are the standard
    ones from the Bayesian workflow literature (R-hat < 1.01 good,
    ESS bulk > 400 usable); divergences are never hidden."""
    notes: list[str] = []
    verdict = "converged"
    if max_r_hat is None:
        verdict = "warning"
        notes.append("R-hat could not be computed.")
    elif max_r_hat > 1.05:
        verdict = "poor"
        notes.append(f"max R-hat {max_r_hat:.3f} > 1.05 — chains disagree; do not trust ranges yet.")
    elif max_r_hat > 1.01:
        verdict = "warning"
        notes.append(f"max R-hat {max_r_hat:.3f} > 1.01 — chains mostly agree, treat ranges with care.")
    if min_ess is not None and min_ess < 400:
        if verdict == "converged":
            verdict = "warning"
        notes.append(f"min ESS (bulk) {min_ess:.0f} < 400 — range tails are noisy; more draws would help.")
    if divergences > 0:
        if verdict == "converged":
            verdict = "warning"
        notes.append(f"{divergences} divergent transition(s) — geometry is difficult somewhere; estimates may be biased.")
    if verdict == "converged":
        notes.append("Chains converged (R-hat <= 1.01, ESS >= 400, no divergences).")
    return verdict, notes


@dataclass
class FitResult:
    engine: str  # e.g. "pymc-marketing"
    engine_version: str
    config: FitConfig
    outcome_metric: str
    week_start: str  # ISO date, first week in fit
    week_end: str  # ISO date, last week in fit
    week_count: int
    total_outcome: float  # observed total over fit period
    baseline_median: float  # intercept+trend+seasonality contribution
    baseline_range_low: float
    baseline_range_high: float
    channels: list[ChannelEstimate]
    diagnostics: Diagnostics
    runtime_seconds: float
    preparation: dict  # data-preparation report (exclusions counted)
    model_notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "engine": self.engine,
            "engine_version": self.engine_version,
            "config": self.config.to_dict(),
            "outcome_metric": self.outcome_metric,
            "week_start": self.week_start,
            "week_end": self.week_end,
            "week_count": self.week_count,
            "total_outcome": self.total_outcome,
            "baseline": {
                "estimate_median": self.baseline_median,
                "range_low": self.baseline_range_low,
                "range_high": self.baseline_range_high,
                "share_of_outcome_median": (
                    self.baseline_median / self.total_outcome
                    if self.total_outcome
                    else None
                ),
            },
            "channels": [c.to_dict() for c in self.channels],
            "diagnostics": self.diagnostics.to_dict(),
            "runtime_seconds": round(self.runtime_seconds, 2),
            "preparation": self.preparation,
            "model_notes": self.model_notes,
        }


class MMMEngine(Protocol):
    """Any MMM implementation (PyMC-Marketing now, Meridian later)."""

    name: str

    def fit(self, prepared, config: FitConfig) -> FitResult:
        """Fit prepared weekly data. Raises NotFittableError when the
        data cannot honestly support a fit."""
        ...
