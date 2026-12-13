"""Stage 1: Weather stability checks and 'Past Predicts Recent' holdout backtest."""

from __future__ import annotations

import datetime
from collections import defaultdict
from dataclasses import asdict, dataclass
from typing import Any

from solar_pipeline.config import SiteConfig
from solar_pipeline.ingest import DailyRecord, IngestResult
from solar_pipeline.simulate import (
    build_int_grid,
    compute_design_geometry_and_cost,
    prepare_simulation_arrays,
    simulate_grid_arrays,
    simulate_single_design,
)


@dataclass(frozen=True)
class AnnualClimateStat:
    year: int
    days_count: int
    mean_sp: float
    min_3day_sp: float


@dataclass(frozen=True)
class BacktestResult:
    status: str  # "pass" | "warning" | "skipped"
    passed: bool
    train_years: list[int]
    holdout_years: list[int]
    chosen_pv_wp: int | None
    chosen_battery_wh: int | None
    chosen_capex: float | None
    train_uptime_low_e_pct: float | None
    train_uptime_mid_e_pct: float | None
    train_uptime_high_e_pct: float | None
    train_worst_year_uptime_pct: float | None
    conservative_bound_pct: float | None
    holdout_uptime_pct: float | None
    message: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def compute_annual_climate_stats(ingest_result: IngestResult) -> list[dict[str, Any]]:
    """Compute annual average Sp and consecutive 3-day worst sunlight for each complete year."""
    by_year: dict[int, list[DailyRecord]] = defaultdict(list)
    for rec in ingest_result.daily_records:
        if rec.is_complete_year:
            by_year[rec.year].append(rec)

    stats: list[dict[str, Any]] = []
    two_days = datetime.timedelta(days=2)

    for yr in sorted(by_year.keys()):
        records = by_year[yr]
        mean_sp = sum(r.sp_kwh_m2 for r in records) / len(records)

        # Only evaluate 3-day rolling sums across truly consecutive calendar days
        dates = [datetime.date(r.year, r.month, r.day) for r in records]
        min_3day = float("inf")
        found_consecutive = False

        for idx in range(len(records) - 2):
            if dates[idx + 2] - dates[idx] == two_days:
                rolling_sum = (
                    records[idx].sp_kwh_m2
                    + records[idx + 1].sp_kwh_m2
                    + records[idx + 2].sp_kwh_m2
                )
                if rolling_sum < min_3day:
                    min_3day = rolling_sum
                found_consecutive = True

        if not found_consecutive:
            min_3day = min(r.sp_kwh_m2 for r in records)

        stats.append(
            asdict(
                AnnualClimateStat(
                    year=yr,
                    days_count=len(records),
                    mean_sp=round(mean_sp, 4),
                    min_3day_sp=round(min_3day, 4),
                )
            )
        )

    return stats


def _slice_hourly_by_years(
    ingest_result: IngestResult,
    target_years: list[int],
) -> tuple[list[float], list[int], list[int]]:
    """Extract chronological hourly slices belonging to target_years."""
    year_set = set(target_years)
    irr_slice: list[float] = []
    hr_slice: list[int] = []
    yr_slice: list[int] = []

    for idx, yr in enumerate(ingest_result.years):
        if yr in year_set:
            irr_slice.append(ingest_result.irradiance_wh_m2[idx])
            hr_slice.append(ingest_result.hours[idx])
            yr_slice.append(yr)

    return irr_slice, hr_slice, yr_slice


def run_holdout_backtest(
    ingest_result: IngestResult,
    config: SiteConfig,
) -> BacktestResult:
    """Test whether sizing on earlier years generalizes to unseen recent years."""
    complete_years = ingest_result.complete_years
    holdout_n = config.weather_validation.holdout_years

    if holdout_n <= 0 or len(complete_years) <= holdout_n:
        return BacktestResult(
            status="skipped",
            passed=True,
            train_years=complete_years,
            holdout_years=[],
            chosen_pv_wp=None,
            chosen_battery_wh=None,
            chosen_capex=None,
            train_uptime_low_e_pct=None,
            train_uptime_mid_e_pct=None,
            train_uptime_high_e_pct=None,
            train_worst_year_uptime_pct=None,
            conservative_bound_pct=None,
            holdout_uptime_pct=None,
            message=(
                f"Holdout backtest skipped (holdout_years={holdout_n}, "
                f"complete_years={len(complete_years)})."
            ),
        )

    train_years = complete_years[:-holdout_n]
    holdout_years = complete_years[-holdout_n:]

    train_irr, train_hr, train_yr = _slice_hourly_by_years(ingest_result, train_years)
    hold_irr, hold_hr, hold_yr = _slice_hourly_by_years(ingest_result, holdout_years)

    pv_values = build_int_grid(config.search_grid.pv_wp_range)
    bat_values = build_int_grid(config.search_grid.battery_wh_range)
    e_low, e_mid, e_high = config.system_assumptions.efficiency_e_range
    max_roof = config.system_assumptions.max_roof_area_m2
    target_pct = config.search_grid.target_uptime * 100.0
    daily_load = config.demand.daily_load_wh
    weights = config.demand.hourly_weights

    feasible_pv = [
        pv_wp
        for pv_wp in pv_values
        if max_roof is None
        or compute_design_geometry_and_cost(pv_wp, bat_values[0], config)[0] <= max_roof + 1e-9
    ]

    if not feasible_pv or not bat_values:
        return BacktestResult(
            status="skipped",
            passed=True,
            train_years=train_years,
            holdout_years=holdout_years,
            chosen_pv_wp=None,
            chosen_battery_wh=None,
            chosen_capex=None,
            train_uptime_low_e_pct=None,
            train_uptime_mid_e_pct=None,
            train_uptime_high_e_pct=None,
            train_worst_year_uptime_pct=None,
            conservative_bound_pct=None,
            holdout_uptime_pct=None,
            message="No roof-feasible design available for holdout backtest.",
        )

    train_prep = prepare_simulation_arrays(
        train_irr,
        train_hr,
        train_yr,
        daily_load,
        weights,
        train_years,
    )
    train_uptime_arr, _, _, _, _, train_year_uptimes_arr = simulate_grid_arrays(
        train_prep,
        feasible_pv,
        bat_values,
        [e_mid],
    )

    # Pick lowest-CAPEX roof-feasible design meeting target_pct on training years
    best_meeting: tuple[float, int, int, int, int, float] | None = None
    best_fallback: tuple[float, float, int, int, int, int, float] | None = None

    for pv_idx, pv_wp in enumerate(feasible_pv):
        for bat_idx, bat_wh in enumerate(bat_values):
            _, _, capex = compute_design_geometry_and_cost(pv_wp, bat_wh, config)
            sim_uptime = float(train_uptime_arr[pv_idx, bat_idx, 0])
            if sim_uptime >= target_pct:
                if best_meeting is None or capex < best_meeting[0]:
                    best_meeting = (capex, pv_wp, bat_wh, pv_idx, bat_idx, sim_uptime)
            if (
                best_fallback is None
                or sim_uptime > best_fallback[0]
                or (sim_uptime == best_fallback[0] and capex < best_fallback[1])
            ):
                best_fallback = (
                    sim_uptime,
                    capex,
                    pv_wp,
                    bat_wh,
                    pv_idx,
                    bat_idx,
                    sim_uptime,
                )

    if best_meeting is not None:
        chosen_capex, chosen_pv, chosen_bat, chosen_pv_idx, chosen_bat_idx, train_mid_uptime = best_meeting
    elif best_fallback is not None:
        _, chosen_capex, chosen_pv, chosen_bat, chosen_pv_idx, chosen_bat_idx, train_mid_uptime = best_fallback
    else:
        return BacktestResult(
            status="skipped",
            passed=True,
            train_years=train_years,
            holdout_years=holdout_years,
            chosen_pv_wp=None,
            chosen_battery_wh=None,
            chosen_capex=None,
            train_uptime_low_e_pct=None,
            train_uptime_mid_e_pct=None,
            train_uptime_high_e_pct=None,
            train_worst_year_uptime_pct=None,
            conservative_bound_pct=None,
            holdout_uptime_pct=None,
            message="No roof-feasible design available for holdout backtest.",
        )

    lh_uptime_arr, _, _, _, _, _ = simulate_grid_arrays(
        train_prep,
        [chosen_pv],
        [chosen_bat],
        [e_low, e_high],
    )
    train_low_uptime = float(lh_uptime_arr[0, 0, 0])
    train_high_uptime = float(lh_uptime_arr[0, 0, 1])

    hold_mid = simulate_single_design(
        hold_irr, hold_hr, hold_yr, daily_load, weights, chosen_pv, chosen_bat, e_mid, holdout_years
    )

    train_worst = (
        float(train_year_uptimes_arr[chosen_pv_idx, chosen_bat_idx, 0].min())
        if train_prep.complete_years
        else train_mid_uptime
    )
    conservative_bound = min(train_low_uptime, train_worst)
    passed = hold_mid.uptime_pct >= conservative_bound

    if passed:
        status = "pass"
        message = (
            f"Pass: Design ({chosen_pv} Wp, {chosen_bat} Wh) trained on "
            f"{train_years[0]}–{train_years[-1]} achieved {hold_mid.uptime_pct:.2f}% "
            f"uptime on unseen {holdout_years[0]}–{holdout_years[-1]} weather, staying "
            f"above the conservative lower bound ({conservative_bound:.2f}%)."
        )
    else:
        status = "warning"
        message = (
            f"Weather-Shift Warning: Design ({chosen_pv} Wp, {chosen_bat} Wh) trained on "
            f"{train_years[0]}–{train_years[-1]} dropped to {hold_mid.uptime_pct:.2f}% "
            f"on unseen {holdout_years[0]}–{holdout_years[-1]} weather (below the "
            f"{conservative_bound:.2f}% conservative bound). Consider sizing using "
            f"worst_year_uptime_pct or the e={e_low:.2f} curve."
        )

    return BacktestResult(
        status=status,
        passed=passed,
        train_years=train_years,
        holdout_years=holdout_years,
        chosen_pv_wp=chosen_pv,
        chosen_battery_wh=chosen_bat,
        chosen_capex=round(chosen_capex, 2),
        train_uptime_low_e_pct=round(train_low_uptime, 4),
        train_uptime_mid_e_pct=round(train_mid_uptime, 4),
        train_uptime_high_e_pct=round(train_high_uptime, 4),
        train_worst_year_uptime_pct=round(train_worst, 4),
        conservative_bound_pct=round(conservative_bound, 4),
        holdout_uptime_pct=round(hold_mid.uptime_pct, 4),
        message=message,
    )
