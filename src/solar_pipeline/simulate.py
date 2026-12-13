"""Stage 2: Readable Python hourly energy-balance simulation across the PV/battery grid."""

from __future__ import annotations

import statistics
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from solar_pipeline.config import SiteConfig
from solar_pipeline.ingest import IngestResult

_EPS = 1e-9


@dataclass(frozen=True)
class SingleSimResult:
    uptime_pct: float
    solar_offset_pct: float
    curtailment_pct: float
    grid_fallback_kwh_year: float
    annual_grid_savings: float
    year_uptimes: dict[int, float]
    battery_trace_wh: list[float] | None = None
    outage_hours: list[bool] | None = None


def build_int_grid(range_spec: list[int]) -> list[int]:
    """Expand [min, max, step] inclusive integer range."""
    lo, hi, step = range_spec
    if step <= 0 or hi < lo:
        raise ValueError(f"Invalid grid range spec: {range_spec}")
    values: list[int] = []
    cur = lo
    while cur <= hi:
        values.append(cur)
        cur += step
    return values


_int_grid = build_int_grid


def compute_design_geometry_and_cost(
    pv_wp: float,
    battery_wh: float,
    config: SiteConfig,
) -> tuple[float, float, float]:
    """Return (roof_area_m2, battery_ah, capex) using config assumptions."""
    roof_area_m2 = pv_wp / (config.system_assumptions.panel_stc_efficiency * 1000.0) # desired w_p / peak power per m**2 gives area required
    battery_ah = battery_wh / config.system_assumptions.system_voltage 
    capex = pv_wp * config.costs.pv_cost_per_wp + battery_wh * config.costs.battery_cost_per_wh
    return roof_area_m2, battery_ah, capex


def simulate_single_design(
    irradiance_wh_m2: list[float],
    hours: list[int],
    years: list[int],
    daily_load_wh: float,
    hourly_weights: list[float],
    pv_wp: float,
    battery_wh: float,
    efficiency_e: float,
    complete_years: list[int],
    grid_tariff_per_kwh: float = 0.0,
    return_trace: bool = False,
    initial_soc_fraction: float = 1.0,
) -> SingleSimResult:
    """Simulate hour-by-hour battery balance for one (PV Wp, Battery Wh, e) setup.

    Implemented as an explicit Python loop for straightforward verification.
    """
    n_hours = len(irradiance_wh_m2)
    if n_hours == 0:
        raise ValueError("Cannot simulate an empty irradiance series")
    if len(hours) != n_hours or len(years) != n_hours:
        raise ValueError("irradiance_wh_m2, hours, and years must have equal length")
    if len(hourly_weights) != 24:
        raise ValueError("hourly_weights must have length 24")
    if pv_wp <= 0.0 or battery_wh <= 0.0:
        raise ValueError("pv_wp and battery_wh must be > 0")
    if efficiency_e <= 0.0 or efficiency_e > 1.0:
        raise ValueError("efficiency_e must be in (0, 1]")
    if initial_soc_fraction < 0.0 or initial_soc_fraction > 1.0:
        raise ValueError("initial_soc_fraction must be in [0, 1]")

    cap = float(battery_wh)
    battery = cap * initial_soc_fraction
    complete_year_set = set(complete_years)

    total_gen_wh = 0.0
    total_demand_wh = 0.0
    curtailed_wh = 0.0
    unserved_wh = 0.0
    total_demand_hours = 0
    served_demand_hours = 0

    year_total_hours: dict[int, int] = defaultdict(int)
    year_served_hours: dict[int, int] = defaultdict(int)

    trace_wh: list[float] | None = [] if return_trace else None
    outage_flags: list[bool] | None = [] if return_trace else None

    for t in range(n_hours):
        hr = hours[t]
        yr = years[t]
        # gen_wh is energy produced (watt-hours) over one hour and watt peak is maximum DC power a panel can produce under 1000W/m^2 irradiance
        gen_wh = pv_wp * (irradiance_wh_m2[t] / 1000.0) * efficiency_e # irradiance is wh/m^2, we scale efficiency-adj panel's rating (W_p) with this number. 
        load_wh = daily_load_wh * hourly_weights[hr] # demand

        total_gen_wh += gen_wh
        total_demand_wh += load_wh

        raw_level = battery + gen_wh - load_wh
        is_outage = False

        if raw_level > cap + _EPS: # the _EPS is a check that this is real curtailment 
            curtailed_wh += raw_level - cap
            battery = cap
        elif raw_level > cap:
            battery = cap
        elif raw_level < -_EPS: #if demand is really more than what is left in battery
            unserved_wh += -raw_level
            battery = 0.0
            is_outage = load_wh > 0.0
        elif raw_level < 0.0:
            # Snap tiny floating-point rounding dust (-_EPS..0) without logging a false outage
            battery = 0.0
        else:
            battery = raw_level

        if load_wh > 0.0:
            total_demand_hours += 1
            if not is_outage:
                served_demand_hours += 1
            if yr in complete_year_set:
                year_total_hours[yr] += 1
                if not is_outage:
                    year_served_hours[yr] += 1

        if trace_wh is not None and outage_flags is not None:
            trace_wh.append(battery)
            outage_flags.append(is_outage)

    uptime_pct = (
        (served_demand_hours / total_demand_hours) * 100.0
        if total_demand_hours > 0
        else 100.0
    ) # partial shortfall is treated as outage in hour count 
    served_wh = max(0.0, total_demand_wh - unserved_wh)
    solar_offset_pct = (
        (served_wh / total_demand_wh) * 100.0 if total_demand_wh > 0.0 else 100.0
    ) # offset mean the amount of hours within each sim period that is solar powered
    curtailment_pct = (
        (curtailed_wh / total_gen_wh) * 100.0 if total_gen_wh > 0.0 else 0.0
    )

    sim_years = max(n_hours / (24.0 * 365.25), 1.0 / 365.25) # A standard calendar year has 365 days, while leap years have 366 days—averaging roughly 365.25 days per year over a four-year cycle. we set the minimum # of sim years as 1 day's worth
    grid_fallback_kwh_year = (unserved_wh / 1000.0) / sim_years
    annual_grid_savings = ((served_wh / 1000.0) / sim_years) * grid_tariff_per_kwh # tariff savings is a user-set value

    year_uptimes: dict[int, float] = {}
    for yr in complete_years: # A weather or irradiance dataset often starts mid-year or ends mid-year, leaving partial years with fewer hours, so we only compute uptime on complete years
        tot = year_total_hours.get(yr, 0)
        srv = year_served_hours.get(yr, 0)
        year_uptimes[yr] = (srv / tot) * 100.0 if tot > 0 else 100.0

    return SingleSimResult(
        uptime_pct=uptime_pct,
        solar_offset_pct=solar_offset_pct,
        curtailment_pct=curtailment_pct,
        grid_fallback_kwh_year=grid_fallback_kwh_year,
        annual_grid_savings=annual_grid_savings,
        year_uptimes=year_uptimes,
        battery_trace_wh=trace_wh,
        outage_hours=outage_flags,
    )


def run_grid_simulation(
    ingest_result: IngestResult,
    config: SiteConfig,
) -> list[dict[str, Any]]:
    """Simulate every (PV Wp, Battery Wh) candidate across [e_low, e_mid, e_high]."""
    pv_values = build_int_grid(config.search_grid.pv_wp_range)
    bat_values = build_int_grid(config.search_grid.battery_wh_range)
    e_levels = config.system_assumptions.efficiency_e_range

    tariff = config.costs.grid_tariff_per_kwh
    daily_load = config.demand.daily_load_wh
    weights = config.demand.hourly_weights

    results: list[dict[str, Any]] = []

    for pv_wp in pv_values:
        for battery_wh in bat_values:
            roof_area_m2, battery_ah, capex = compute_design_geometry_and_cost(
                pv_wp, battery_wh, config
            )

            eff_results = [
                simulate_single_design(
                    irradiance_wh_m2=ingest_result.irradiance_wh_m2,
                    hours=ingest_result.hours,
                    years=ingest_result.years,
                    daily_load_wh=daily_load,
                    hourly_weights=weights,
                    pv_wp=pv_wp,
                    battery_wh=battery_wh,
                    efficiency_e=eff,
                    complete_years=ingest_result.complete_years,
                    grid_tariff_per_kwh=tariff,
                )
                for eff in e_levels
            ]
            res_low, res_mid, res_high = eff_results

            if res_mid.year_uptimes:
                worst_year = min(
                    res_mid.year_uptimes,
                    key=lambda y: res_mid.year_uptimes[y],
                )
                yearly_vals = list(res_mid.year_uptimes.values())
                worst_year_uptime = min(yearly_vals)
                median_year_uptime = statistics.median(yearly_vals)
                best_year_uptime = max(yearly_vals)
            else:
                worst_year = None
                worst_year_uptime = res_mid.uptime_pct
                median_year_uptime = res_mid.uptime_pct
                best_year_uptime = res_mid.uptime_pct

            payback_years = (
                capex / res_mid.annual_grid_savings
                if res_mid.annual_grid_savings > 0.0
                else None
            ) # payback period is sensitive to market prices of panel + battery, and tariff rate

            results.append(
                {
                    "pv_wp": int(pv_wp),
                    "battery_wh": int(battery_wh),
                    "battery_ah": round(battery_ah, 1),
                    "roof_area_m2": round(roof_area_m2, 3),
                    "capex": round(capex, 2),
                    "uptime_pct": round(res_mid.uptime_pct, 4),
                    "uptime_low_e_pct": round(res_low.uptime_pct, 4),
                    "uptime_high_e_pct": round(res_high.uptime_pct, 4),
                    "worst_year": worst_year,
                    "worst_year_uptime_pct": round(worst_year_uptime, 4),
                    "median_year_uptime_pct": round(median_year_uptime, 4),
                    "best_year_uptime_pct": round(best_year_uptime, 4),
                    "solar_offset_pct": round(res_mid.solar_offset_pct, 4),
                    "curtailment_pct": round(res_mid.curtailment_pct, 4),
                    "grid_fallback_kwh_year": round(res_mid.grid_fallback_kwh_year, 3),
                    "payback_years": (
                        round(payback_years, 2) if payback_years is not None else None
                    ),
                }
            )

    return results
