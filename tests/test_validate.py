"""Tests for Stage 1 weather stability and holdout backtest (validate.py)."""

from solar_pipeline.config import (
    CostConfig,
    DemandConfig,
    ParetoConfig,
    SearchGridConfig,
    SiteConfig,
    SiteInfo,
    SystemAssumptions,
    WeatherValidationConfig,
    resolve_hourly_weights,
)
from solar_pipeline.ingest import DailyRecord, IngestResult
from solar_pipeline.validate import compute_annual_climate_stats, run_holdout_backtest


def _make_synthetic_ingest(year_sp_map: dict[int, float]) -> IngestResult:
    years: list[int] = []
    months: list[int] = []
    days: list[int] = []
    hours: list[int] = []
    irr: list[float] = []
    daily: list[DailyRecord] = []

    for yr, target_sp in sorted(year_sp_map.items()):
        # Distribute target_sp * 1000 across 4 midday hours (10..13)
        hourly_val = (target_sp * 1000.0) / 4.0
        for d in range(1, 31):
            for h in range(24):
                years.append(yr)
                months.append(1)
                days.append(d)
                hours.append(h)
                irr.append(hourly_val if 10 <= h <= 13 else 0.0)
            daily.append(
                DailyRecord(
                    date_str=f"{yr:04d}-01-{d:02d}",
                    year=yr,
                    month=1,
                    day=d,
                    sp_kwh_m2=target_sp,
                    is_complete_year=True,
                )
            )

    complete_yrs = sorted(year_sp_map.keys())
    return IngestResult(
        years=years,
        months=months,
        days=days,
        hours=hours,
        irradiance_wh_m2=irr,
        daily_records=daily,
        complete_years=complete_yrs,
        partial_years=[],
        qc_summary={"complete_days": len(daily)},
    )


def _make_test_config(holdout_years: int = 2) -> SiteConfig:
    return SiteConfig(
        site=SiteInfo("syn", "Synthetic Site", ""),
        demand=DemandConfig(1000.0, "daytime_shifted", resolve_hourly_weights("daytime_shifted")),
        system_assumptions=SystemAssumptions([0.70, 0.75, 0.80], 0.16, 12.0, 12.0),
        costs=CostConfig(5000.0, 2000.0, 1400.0),
        search_grid=SearchGridConfig([400, 1200, 400], [600, 2400, 600], 0.99),
        weather_validation=WeatherValidationConfig(holdout_years=holdout_years),
        pareto=ParetoConfig("capex", "uptime_pct", True),
    )


def test_backtest_passes_on_stable_weather() -> None:
    ingest = _make_synthetic_ingest({2018: 5.0, 2019: 5.0, 2020: 5.0, 2021: 5.0, 2022: 5.0})
    cfg = _make_test_config(holdout_years=2)
    stats = compute_annual_climate_stats(ingest)
    assert len(stats) == 5
    assert stats[0]["mean_sp"] == 5.0
    assert stats[0]["min_3day_sp"] == 15.0

    bt = run_holdout_backtest(ingest, cfg)
    assert bt.status == "pass"
    assert bt.passed is True
    assert bt.train_years == [2018, 2019, 2020]
    assert bt.holdout_years == [2021, 2022]


def test_min_3day_sp_skips_calendar_gaps() -> None:
    # Days 1, 2 (sum with gap shouldn't count), then 10, 11, 12 consecutive (3 * 5.0 = 15.0)
    daily = [
        DailyRecord("2020-01-01", 2020, 1, 1, 1.0, True),
        DailyRecord("2020-01-02", 2020, 1, 2, 1.0, True),
        DailyRecord("2020-01-10", 2020, 1, 10, 5.0, True),
        DailyRecord("2020-01-11", 2020, 1, 11, 5.0, True),
        DailyRecord("2020-01-12", 2020, 1, 12, 5.0, True),
    ]
    ingest = IngestResult([], [], [], [], [], daily, [2020], [], {})
    stats = compute_annual_climate_stats(ingest)
    assert stats[0]["min_3day_sp"] == 15.0


def test_backtest_warns_on_cloudier_holdout_years() -> None:
    ingest = _make_synthetic_ingest({2018: 5.5, 2019: 5.5, 2020: 5.5, 2021: 1.0, 2022: 1.0})
    cfg = _make_test_config(holdout_years=2)
    bt = run_holdout_backtest(ingest, cfg)
    assert bt.status == "warning"
    assert bt.passed is False
    assert bt.holdout_uptime_pct is not None
    assert bt.conservative_bound_pct is not None
    assert bt.holdout_uptime_pct < bt.conservative_bound_pct
