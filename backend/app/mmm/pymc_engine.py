"""PyMC-Marketing implementation of the MMM engine interface.

Model (documented, principled defaults — not tuned to the ground truth):
- Geometric adstock (l_max=8 weeks carry-over) + logistic saturation,
  the PyMC-Marketing defaults for weekly data.
- Yearly seasonality: 2 Fourier pairs.
- Linear trend control (scaled week index) so a growing business is not
  misread as channel effect.
- Priors: PyMC-Marketing defaults for adstock/saturation-lambda, with
  regularizing domain priors on the scaled outcome — intercept
  Normal(0.5, 0.5) (an established business has a positive baseline,
  roughly half of peak weekly outcome), saturation beta HalfNormal(0.5)
  (one channel rarely exceeds half of peak weekly outcome), trend
  Normal(0, 0.5), Fourier Laplace(0, 0.5). Disclosed iteration: the
  first SAMPLE fit with fully-default priors produced a negative
  baseline and failed ground-truth recovery; these generic regularizing
  priors (not fitted to the ground truth) replaced them. No lift-test
  calibration yet — ranges are model-only doubt.
- National weekly grain (see prepare.py). Geo-level fit is the named
  next step, not silently claimed.

Channel contribution per posterior draw is summed over weeks to give the
total incremental outcome distribution per channel; the reported range
is the central credible interval. Baseline per draw = model mean (mu)
minus summed channel contributions, so baseline + channels = modelled
total by construction.
"""

from __future__ import annotations

import time
import warnings

from .engine import (
    ChannelEstimate,
    Diagnostics,
    FitConfig,
    FitResult,
    diagnostics_verdict,
)
from .prepare import PreparedData


class PyMCMarketingEngine:
    name = "pymc-marketing"

    def fit(self, prepared: PreparedData, config: FitConfig) -> FitResult:
        # Heavy imports deferred: the API server must start fast and must
        # never attempt MCMC on request (Render free tier). Fitting is a
        # CLI/job action; results are stored and served.
        import numpy as np
        import pandas as pd
        import pymc_marketing
        from pymc_extras.prior import Prior
        from pymc_marketing.mmm import GeometricAdstock, LogisticSaturation, MMM

        n = len(prepared.weeks)
        frame = pd.DataFrame({"date": pd.to_datetime(prepared.weeks)})
        for ch in prepared.channels:
            frame[ch] = prepared.spend[ch]
        # Scaled linear trend control in [-0.5, 0.5].
        frame["trend"] = np.linspace(-0.5, 0.5, n)
        y = pd.Series(prepared.outcome, name="y")

        mmm = MMM(
            date_column="date",
            channel_columns=list(prepared.channels),
            control_columns=["trend"],
            adstock=GeometricAdstock(l_max=8),
            saturation=LogisticSaturation(),
            yearly_seasonality=config.yearly_seasonality,
            model_config={
                "intercept": Prior("Normal", mu=0.5, sigma=0.5, dims=()),
                "saturation_beta": Prior("HalfNormal", sigma=0.5, dims="channel"),
                "gamma_control": Prior("Normal", mu=0, sigma=0.5, dims="control"),
                "gamma_fourier": Prior("Laplace", mu=0, b=0.5, dims="fourier_mode"),
            },
        )

        start = time.time()
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            idata = mmm.fit(
                frame,
                y,
                random_seed=config.random_seed,
                progressbar=False,
                draws=config.draws,
                tune=config.tune,
                chains=config.chains,
                cores=min(config.chains, 4),
                target_accept=config.target_accept,
                nuts_sampler=config.nuts_sampler,
            )
        runtime = time.time() - start

        post = idata["posterior"]
        # Contributions/mu are on the scaled outcome (target / max).
        # Convert to original units with the model's target scale.
        scales = mmm.get_scales_as_xarray()
        target_scale = float(
            next(v for k, v in scales.items() if "target" in str(k).lower()).values
        )
        alpha = (1.0 - config.credible_interval) / 2.0
        total_outcome = float(sum(prepared.outcome))

        # channel_contribution: (chain, draw, date, channel), original scale.
        contrib = post["channel_contribution"]
        channels_out: list[ChannelEstimate] = []
        for ch in prepared.channels:
            per_draw_total = (
                contrib.sel(channel=ch).sum(dim="date").values.ravel()
                * target_scale
            )
            spend_total = float(sum(prepared.spend[ch]))
            median = float(np.median(per_draw_total))
            channels_out.append(
                ChannelEstimate(
                    channel=ch,
                    total_spend_usd=round(spend_total, 2),
                    estimate_median=round(median, 1),
                    estimate_mean=round(float(np.mean(per_draw_total)), 1),
                    range_low=round(float(np.quantile(per_draw_total, alpha)), 1),
                    range_high=round(
                        float(np.quantile(per_draw_total, 1.0 - alpha)), 1
                    ),
                    share_of_outcome_median=round(median / total_outcome, 4)
                    if total_outcome
                    else 0.0,
                    outcome_per_dollar_median=round(median / spend_total, 5)
                    if spend_total > 0
                    else None,
                    cost_per_outcome_median=round(spend_total / median, 2)
                    if median > 0
                    else None,
                )
            )
        channels_out.sort(key=lambda c: -c.estimate_median)

        # Baseline per draw: mu minus all channel contributions, summed
        # over weeks. Robust to however intercept/trend/seasonality split.
        mu_total = post["mu"].sum(dim="date").values.ravel() * target_scale
        media_total = (
            contrib.sum(dim=("date", "channel")).values.ravel() * target_scale
        )
        baseline_draws = mu_total - media_total

        diagnostics = self._diagnostics(idata)

        notes = [
            "National weekly fit; geo-level (channel x state) is the next step.",
            "Geometric adstock (8-week carry-over) + logistic saturation; "
            "2 Fourier yearly-seasonality pairs; linear trend control.",
            "Regularizing domain priors (intercept Normal(0.5,0.5), "
            "saturation beta HalfNormal(0.5) on scaled outcome); no "
            "lift-test calibration yet — ranges are model-only doubt "
            "until experiments calibrate them.",
        ]
        modelled_total = float(np.median(mu_total))
        if total_outcome and abs(modelled_total - total_outcome) / total_outcome > 0.1:
            notes.append(
                f"Modelled total ({modelled_total:,.0f}) differs from observed "
                f"total ({total_outcome:,.0f}) by >10% — treat shares with care."
            )

        return FitResult(
            engine=self.name,
            engine_version=getattr(pymc_marketing, "__version__", "unknown"),
            config=config,
            outcome_metric=prepared.outcome_metric,
            week_start=prepared.weeks[0].isoformat(),
            week_end=prepared.weeks[-1].isoformat(),
            week_count=n,
            total_outcome=round(total_outcome, 1),
            baseline_median=round(float(np.median(baseline_draws)), 1),
            baseline_range_low=round(float(np.quantile(baseline_draws, alpha)), 1),
            baseline_range_high=round(
                float(np.quantile(baseline_draws, 1.0 - alpha)), 1
            ),
            channels=channels_out,
            diagnostics=diagnostics,
            runtime_seconds=runtime,
            preparation=prepared.report,
            model_notes=notes,
        )

    @staticmethod
    def _diagnostics(idata) -> Diagnostics:
        import arviz as az
        import numpy as np

        post = idata["posterior"].to_dataset()
        # Convergence of the parameters that drive channel effects, not
        # every deterministic contribution cell.
        param_vars = [
            v
            for v in (
                "adstock_alpha",
                "saturation_lam",
                "saturation_beta",
                "intercept_contribution",
                "gamma_fourier",
                "gamma_control",
                "y_sigma",
            )
            if v in post.data_vars
        ]
        max_r_hat = None
        min_ess = None
        try:
            rhat = az.rhat(post[param_vars])
            max_r_hat = float(
                max(float(rhat[v].max().values) for v in param_vars)
            )
            ess = az.ess(post[param_vars], method="bulk")
            min_ess = float(min(float(ess[v].min().values) for v in param_vars))
        except Exception:
            pass  # verdict function reports "could not be computed"
        divergences = 0
        try:
            divergences = int(
                np.asarray(idata["sample_stats"]["diverging"].values).sum()
            )
        except Exception:
            pass
        verdict, notes = diagnostics_verdict(max_r_hat, min_ess, divergences)
        return Diagnostics(
            max_r_hat=round(max_r_hat, 4) if max_r_hat is not None else None,
            min_ess_bulk=round(min_ess, 1) if min_ess is not None else None,
            divergences=divergences,
            verdict=verdict,
            notes=notes,
        )
