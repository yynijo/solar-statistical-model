"""Tests for Stage 2 hourly battery simulation (simulate.py)."""

from pathlib import Path

import pytest

from solar_pipeline.config import load_site_config, resolve_hourly_weights
from solar_pipeline.ingest import load_irradiance_csv
from solar_pipeline.simulate import simulate_single_design


def test_battery_bounds_curtailment_and_outage() -> None:
    # 24 hours: 4 hours demand at 10..13 (500 Wh each = 2,000 Wh/day)
    # Day starts full (1,000 Wh). Zero sun -> hours 10 & 11 served (1,000 -> 500 -> 0), hours 12 & 13 outage!
    irr = [0.0] * 24
    hours = list(range(24))
    years = [2022] * 24
    weights = resolve_hourly_weights("daytime_shifted")

    res = simulate_single_design(
        irradiance_wh_m2=irr,
        hours=hours,
        years=years,
        daily_load_wh=2000.0,
        hourly_weights=weights,
        pv_wp=1000.0,
        battery_wh=1000.0,
        efficiency_e=0.75,
        complete_years=[2022],
        return_trace=True,
    )
    assert res.uptime_pct == pytest.approx(50.0)
    assert res.battery_trace_wh is not None
    assert min(res.battery_trace_wh) >= 0.0
    assert max(res.battery_trace_wh) <= 1000.0

    # High irradiance -> curtailment occurs and 100% uptime
    irr_sunny = [1000.0 if 10 <= h <= 13 else 0.0 for h in range(24)]
    res_sunny = simulate_single_design(
        irradiance_wh_m2=irr_sunny,
        hours=hours,
        years=years,
        daily_load_wh=2000.0,
        hourly_weights=weights,
        pv_wp=2000.0,
        battery_wh=1000.0,
        efficiency_e=0.75,
        complete_years=[2022],
    )
    assert res_sunny.uptime_pct == pytest.approx(100.0)
    assert res_sunny.curtailment_pct > 0.0


def test_initial_soc_and_rounding_dust_boundary() -> None:
    # Starting at 0% SoC with exact 1,000 Wh load and 1,000.0000000000 - 1e-13 generation
    # should NOT trigger a false outage from floating-point rounding dust.
    weights = resolve_hourly_weights("daytime_shifted")
    irr = [0.0] * 24
    # 1000 Wp * (I / 1000) * 1.0 = 500 Wh per active hour (10..13), minus tiny 1e-13 dust
    for h in (10, 11, 12, 13):
        irr[h] = 500.0 - 1e-13

    res = simulate_single_design(
        irradiance_wh_m2=irr,
        hours=list(range(24)),
        years=[2022] * 24,
        daily_load_wh=2000.0,
        hourly_weights=weights,
        pv_wp=1000.0,
        battery_wh=1000.0,
        efficiency_e=1.0,
        complete_years=[2022],
        initial_soc_fraction=0.0,
    )
    assert res.uptime_pct == pytest.approx(100.0)

    with pytest.raises(ValueError):
        simulate_single_design([], [], [], 1000.0, weights, 1000.0, 1000.0, 0.75, [])
    with pytest.raises(ValueError):
        simulate_single_design(irr, list(range(24)), [2022] * 24, 1000.0, weights, -10.0, 1000.0, 0.75, [])


def test_monotonic_uptime_across_efficiency_on_terban() -> None:
    terban = Path("data/Terban_irradiance.csv")
    cfg_path = Path("configs/terban_rt22.yaml")
    if not terban.exists() or not cfg_path.exists():
        pytest.skip("Terban dataset or config not present")

    cfg = load_site_config(cfg_path)
    ingest = load_irradiance_csv(cfg.site.irradiance_csv)
    uptimes = []
    for eff in cfg.system_assumptions.efficiency_e_range:
        sim = simulate_single_design(
            ingest.irradiance_wh_m2,
            ingest.hours,
            ingest.years,
            cfg.demand.daily_load_wh,
            cfg.demand.hourly_weights,
            pv_wp=1000.0,
            battery_wh=3600.0,
            efficiency_e=eff,
            complete_years=ingest.complete_years,
            grid_tariff_per_kwh=cfg.costs.grid_tariff_per_kwh,
        )
        uptimes.append(sim.uptime_pct)

    assert uptimes[0] <= uptimes[1] <= uptimes[2]
