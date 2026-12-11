"""MMM engine package: interface, data preparation, PyMC-Marketing impl."""

from .engine import FitConfig, FitResult, MMMEngine, NotFittableError
from .prepare import PreparedData, prepare_national_weekly

__all__ = [
    "FitConfig",
    "FitResult",
    "MMMEngine",
    "NotFittableError",
    "PreparedData",
    "prepare_national_weekly",
]
