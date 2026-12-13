"""Stage 2: Numba-accelerated hourly energy-balance simulation across the PV/battery grid."""

from __future__ import annotations

import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from numba import njit, prange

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


@dataclass(frozen=True)
class PreparedSimData:
    irr_kw_m2: np.ndarray
    load_wh: np.ndarray
    year_idx: np.ndarray
    year_total_hours: np.ndarray
    total_demand_hours: int
    total_demand_wh: float
    complete_years: list[int]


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


def prepare_simulation_arrays(
    irradiance_wh_m2: Sequence[float],
    hours: Sequence[int],
    years: Sequence[int],
    daily_load_wh: float,
    hourly_weights: Sequence[float],
    complete_years: Sequence[int],
) -> PreparedSimData:
    """Convert hourly inputs into contiguous NumPy arrays and precompute invariants. idea is that demand load and year_total_hours are re-computed values and don't change"""
    n_hours = len(irradiance_wh_m2)
    if n_hours == 0:
        raise ValueError("Cannot simulate an empty irradiance series")
    if len(hours) != n_hours or len(years) != n_hours:
        raise ValueError("irradiance_wh_m2, hours, and years must have equal length")
    if len(hourly_weights) != 24:
        raise ValueError("hourly_weights must have length 24")

    irr_kw_m2 = np.ascontiguousarray(irradiance_wh_m2, dtype=np.float64) / 1000.0
    weights_arr = np.asarray(hourly_weights, dtype=np.float64)
    hours_arr = np.asarray(hours, dtype=np.int32)
    load_wh = np.ascontiguousarray(daily_load_wh * weights_arr[hours_arr], dtype=np.float64) # demand

    complete_list = [int(yr) for yr in complete_years]
    year_to_idx = {yr: idx for idx, yr in enumerate(complete_list)}
    year_idx = np.array([year_to_idx.get(int(yr), -1) for yr in years], dtype=np.int32)

    has_load = load_wh > 0.0
    total_demand_hours = int(np.count_nonzero(has_load))
    total_demand_wh = float(np.sum(load_wh))

    if complete_list:
        valid_load_years = year_idx[has_load & (year_idx >= 0)]
        year_total_hours = np.bincount(valid_load_years, minlength=len(complete_list)).astype(np.int64)
    else:
        year_total_hours = np.zeros(0, dtype=np.int64)

    return PreparedSimData(
        irr_kw_m2=irr_kw_m2,
        load_wh=load_wh,
        year_idx=year_idx,
        year_total_hours=year_total_hours,
        total_demand_hours=total_demand_hours,
        total_demand_wh=total_demand_wh,
        complete_years=complete_list,
    )

# cache=True saves compiled binary on disk, so this entire function can be reused again without compile cost
@njit(cache=True)
def _simulate_one_njit(
    irr_kw_m2: np.ndarray,
    load_wh: np.ndarray,
    year_idx: np.ndarray,
    year_served_row: np.ndarray,
    pv_wp: float,
    battery_wh: float,
    efficiency_e: float,
    initial_soc_fraction: float,
    record_trace: bool,
    trace_wh: np.ndarray,
    outage_flags: np.ndarray,
) -> tuple[float, float, float, int]:
    '''_simulate_one_njit is called from _simulate_grid_njit, where many combinations run in parallel across CPU threads '''
    n_hours = irr_kw_m2.shape[0]
    cap = float(battery_wh)
    battery = cap * initial_soc_fraction

    total_gen_wh = 0.0
    curtailed_wh = 0.0
    unserved_wh = 0.0
    served_demand_hours = 0

    for t in range(n_hours):
        # gen_wh is energy produced (watt-hours) over one hour and watt peak is maximum DC power a panel can produce under 1000W/m^2 irradiance
        gen_wh = pv_wp * irr_kw_m2[t] * efficiency_e # irradiance is wh/m^2, we scale efficiency-adj panel's rating (W_p) with this number. 
        load_wh_t = load_wh[t]

        total_gen_wh += gen_wh

        raw_level = battery + gen_wh - load_wh_t
        is_outage = False

        if raw_level > cap + _EPS: # the _EPS is a check that this is real curtailment 
            curtailed_wh += raw_level - cap
            battery = cap
        elif raw_level > cap:
            battery = cap
        elif raw_level < -_EPS: #if demand is really more than what is left in battery
            unserved_wh += -raw_level
            battery = 0.0
            is_outage = load_wh_t > 0.0
        elif raw_level < 0.0:
            # Snap tiny floating-point rounding dust (-_EPS..0) without logging a false outage
            battery = 0.0
        else:
            battery = raw_level

        if load_wh_t > 0.0 and not is_outage:
            served_demand_hours += 1
            y_idx = year_idx[t]
            if y_idx >= 0:
                year_served_row[y_idx] += 1

        # purpose of this is to store the boolean output flags (outage_flags) and battery's remaining energy (trace_wh)
        if record_trace:
            trace_wh[t] = battery
            outage_flags[t] = is_outage

    return total_gen_wh, curtailed_wh, unserved_wh, served_demand_hours


@njit(parallel=True, cache=True)
def _simulate_grid_njit(
    irr_kw_m2: np.ndarray,
    load_wh: np.ndarray,
    year_idx: np.ndarray,
    year_total_hours: np.ndarray,
    total_demand_hours: int,
    total_demand_wh: float,
    pv_values: np.ndarray,
    bat_values: np.ndarray,
    eff_values: np.ndarray,
    grid_tariff_per_kwh: float,
    initial_soc_fraction: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    n_hours = irr_kw_m2.shape[0]
    n_pv = pv_values.shape[0]
    n_bat = bat_values.shape[0]
    n_eff = eff_values.shape[0]
    n_years = year_total_hours.shape[0]
    n_combos = n_pv * n_bat * n_eff

    uptime_out = np.empty(n_combos, dtype=np.float64)
    solar_offset_out = np.empty(n_combos, dtype=np.float64)
    curtailment_out = np.empty(n_combos, dtype=np.float64)
    grid_fallback_out = np.empty(n_combos, dtype=np.float64)
    annual_savings_out = np.empty(n_combos, dtype=np.float64)
    year_served = np.zeros((n_combos, n_years), dtype=np.int64) # allocate the entire memory needed upfront, then pass slices (i.e. years_served[combo_idx] into the simulator on every call) to save on repeated memory allocation
    year_uptimes_out = np.empty((n_combos, n_years), dtype=np.float64)

    sim_years = max(n_hours / (24.0 * 365.25), 1.0 / 365.25) # A standard calendar year has 365 days, while leap years have 366 days—averaging roughly 365.25 days per year over a four-year cycle. we set the minimum # of sim years as 1 day's worth
    empty_trace = np.empty(0, dtype=np.float64)
    empty_outage = np.empty(0, dtype=np.bool_)

    for combo_idx in prange(n_combos): # prange is numba's parallel loop - iterations can run concurrently across multiple CPU threads when iterations are independent
        e_idx = combo_idx % n_eff # 
        tmp = combo_idx // n_eff
        bat_idx = tmp % n_bat
        pv_idx = tmp // n_bat

        total_gen_wh, curtailed_wh, unserved_wh, served_demand_hours = _simulate_one_njit(
            irr_kw_m2,
            load_wh,
            year_idx,
            year_served[combo_idx],
            pv_values[pv_idx],
            bat_values[bat_idx],
            eff_values[e_idx],
            initial_soc_fraction,
            False,
            empty_trace,
            empty_outage,
        ) 

        uptime_out[combo_idx] = (
            (served_demand_hours / total_demand_hours) * 100.0
            if total_demand_hours > 0
            else 100.0
        ) # partial shortfall is treated as outage in hour count 
        served_wh = max(0.0, total_demand_wh - unserved_wh)
        solar_offset_out[combo_idx] = (
            (served_wh / total_demand_wh) * 100.0 if total_demand_wh > 0.0 else 100.0
        ) # offset mean the amount of hours within each sim period that is solar powered
        curtailment_out[combo_idx] = (
            (curtailed_wh / total_gen_wh) * 100.0 if total_gen_wh > 0.0 else 0.0
        )
        grid_fallback_out[combo_idx] = (unserved_wh / 1000.0) / sim_years
        annual_savings_out[combo_idx] = ((served_wh / 1000.0) / sim_years) * grid_tariff_per_kwh # tariff savings is a user-set value

        for k in range(n_years):
            tot = year_total_hours[k]
            srv = year_served[combo_idx, k]
            year_uptimes_out[combo_idx, k] = (srv / tot) * 100.0 if tot > 0 else 100.0

    return (
        uptime_out,
        solar_offset_out,
        curtailment_out,
        grid_fallback_out,
        annual_savings_out,
        year_uptimes_out,
    )


def simulate_grid_arrays(
    prepared: PreparedSimData,
    pv_values: Sequence[float],
    bat_values: Sequence[float],
    eff_values: Sequence[float],
    grid_tariff_per_kwh: float = 0.0,
    initial_soc_fraction: float = 1.0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Run the parallel Numba grid kernel and return arrays shaped (n_pv, n_bat, n_eff, ...)."""
    pv_arr = np.ascontiguousarray(pv_values, dtype=np.float64)
    bat_arr = np.ascontiguousarray(bat_values, dtype=np.float64)
    eff_arr = np.ascontiguousarray(eff_values, dtype=np.float64)

    if pv_arr.size == 0 or bat_arr.size == 0 or eff_arr.size == 0:
        raise ValueError("pv_values, bat_values, and eff_values must be non-empty")
    if np.any(pv_arr <= 0.0) or np.any(bat_arr <= 0.0):
        raise ValueError("pv_wp and battery_wh must be > 0")
    if np.any(eff_arr <= 0.0) or np.any(eff_arr > 1.0):
        raise ValueError("efficiency_e must be in (0, 1]")
    if initial_soc_fraction < 0.0 or initial_soc_fraction > 1.0:
        raise ValueError("initial_soc_fraction must be in [0, 1]")

    uptime, solar_offset, curtailment, grid_fallback, annual_savings, year_uptimes = (
        _simulate_grid_njit(
            prepared.irr_kw_m2,
            prepared.load_wh,
            prepared.year_idx,
            prepared.year_total_hours,
            prepared.total_demand_hours,
            prepared.total_demand_wh,
            pv_arr,
            bat_arr,
            eff_arr,
            float(grid_tariff_per_kwh),
            float(initial_soc_fraction),
        )
    )
    # Previous implementation: each (pv_wp, battery_wh) ran simulate_single_design across efficiency levels, creating SingleSimResult objects and appending summary metrics directly into a list[dict] via nested Python loops.
    # Current implementation: _simulate_grid_njit runs independent combinations in parallel via prange and writes directly into flat 1D NumPy output arrays (indexed by combo_idx), which simulate_grid_arrays then reshapes into
    # (n_pv, n_bat, n_eff) before run_grid_simulation formats the final list[dict].
    shape = (pv_arr.shape[0], bat_arr.shape[0], eff_arr.shape[0])
    n_years = len(prepared.complete_years)
    return (
        uptime.reshape(shape),
        solar_offset.reshape(shape),
        curtailment.reshape(shape),
        grid_fallback.reshape(shape),
        annual_savings.reshape(shape),
        year_uptimes.reshape(shape + (n_years,)),
    )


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
    """Simulate hour-by-hour battery balance for one (PV Wp, Battery Wh, e) setup."""
    if pv_wp <= 0.0 or battery_wh <= 0.0:
        raise ValueError("pv_wp and battery_wh must be > 0")
    if efficiency_e <= 0.0 or efficiency_e > 1.0:
        raise ValueError("efficiency_e must be in (0, 1]")
    if initial_soc_fraction < 0.0 or initial_soc_fraction > 1.0:
        raise ValueError("initial_soc_fraction must be in [0, 1]")

    prepared = prepare_simulation_arrays(
        irradiance_wh_m2=irradiance_wh_m2,
        hours=hours,
        years=years,
        daily_load_wh=daily_load_wh,
        hourly_weights=hourly_weights,
        complete_years=complete_years,
    )
    year_served = np.zeros(len(prepared.complete_years), dtype=np.int64)

    n_hours = prepared.irr_kw_m2.shape[0]
    trace_arr = np.empty(n_hours if return_trace else 0, dtype=np.float64)
    outage_arr = np.empty(n_hours if return_trace else 0, dtype=np.bool_)

    total_gen_wh, curtailed_wh, unserved_wh, served_demand_hours = _simulate_one_njit(
        prepared.irr_kw_m2,
        prepared.load_wh,
        prepared.year_idx,
        year_served,
        float(pv_wp),
        float(battery_wh),
        float(efficiency_e),
        float(initial_soc_fraction),
        return_trace,
        trace_arr,
        outage_arr,
    )

    trace_wh_out = trace_arr.tolist() if return_trace else None # convert back for downstream processsings
    outage_flags_out = outage_arr.tolist() if return_trace else None

    total_demand_hours = prepared.total_demand_hours
    total_demand_wh = prepared.total_demand_wh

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
    for k, yr in enumerate(prepared.complete_years): # A weather or irradiance dataset often starts mid-year or ends mid-year, leaving partial years with fewer hours, so we only compute uptime on complete years
        tot = int(prepared.year_total_hours[k])
        srv = int(year_served[k])
        year_uptimes[yr] = (srv / tot) * 100.0 if tot > 0 else 100.0

    return SingleSimResult(
        uptime_pct=uptime_pct,
        solar_offset_pct=solar_offset_pct,
        curtailment_pct=curtailment_pct,
        grid_fallback_kwh_year=grid_fallback_kwh_year,
        annual_grid_savings=annual_grid_savings,
        year_uptimes=year_uptimes,
        battery_trace_wh=trace_wh_out,
        outage_hours=outage_flags_out,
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

    prepared = prepare_simulation_arrays(
        irradiance_wh_m2=ingest_result.irradiance_wh_m2,
        hours=ingest_result.hours,
        years=ingest_result.years,
        daily_load_wh=daily_load,
        hourly_weights=weights,
        complete_years=ingest_result.complete_years,
    )
    uptime, solar_offset, curtailment, grid_fallback, annual_savings, year_uptimes = (
        simulate_grid_arrays(
            prepared=prepared,
            pv_values=pv_values,
            bat_values=bat_values,
            eff_values=e_levels,
            grid_tariff_per_kwh=tariff,
        )
    )

    complete_years = prepared.complete_years
    results: list[dict[str, Any]] = []

    for pv_idx, pv_wp in enumerate(pv_values):
        for bat_idx, battery_wh in enumerate(bat_values):
            roof_area_m2, battery_ah, capex = compute_design_geometry_and_cost(
                pv_wp, battery_wh, config
            )

            uptime_low = float(uptime[pv_idx, bat_idx, 0]) #hardcoded efficiency. assumes length & order of input arrayi
            uptime_mid = float(uptime[pv_idx, bat_idx, 1])
            uptime_high = float(uptime[pv_idx, bat_idx, 2])
            mid_offset = float(solar_offset[pv_idx, bat_idx, 1])
            mid_curtailment = float(curtailment[pv_idx, bat_idx, 1])
            mid_fallback = float(grid_fallback[pv_idx, bat_idx, 1])
            mid_savings = float(annual_savings[pv_idx, bat_idx, 1])

            if complete_years:
                mid_year_map = {
                    yr: float(year_uptimes[pv_idx, bat_idx, 1, k])
                    for k, yr in enumerate(complete_years)
                }
                worst_year = min(mid_year_map, key=lambda y: mid_year_map[y])
                yearly_vals = list(mid_year_map.values())
                worst_year_uptime = min(yearly_vals)
                median_year_uptime = statistics.median(yearly_vals)
                best_year_uptime = max(yearly_vals)
            else:
                worst_year = None
                worst_year_uptime = uptime_mid
                median_year_uptime = uptime_mid
                best_year_uptime = uptime_mid

            payback_years = (
                capex / mid_savings
                if mid_savings > 0.0
                else None
            ) # payback period is sensitive to market prices of panel + battery, and tariff rate

            results.append(
                {
                    "pv_wp": int(pv_wp),
                    "battery_wh": int(battery_wh),
                    "battery_ah": round(battery_ah, 1),
                    "roof_area_m2": round(roof_area_m2, 3),
                    "capex": round(capex, 2),
                    "uptime_pct": round(uptime_mid, 4),
                    "uptime_low_e_pct": round(uptime_low, 4),
                    "uptime_high_e_pct": round(uptime_high, 4),
                    "worst_year": worst_year,
                    "worst_year_uptime_pct": round(worst_year_uptime, 4),
                    "median_year_uptime_pct": round(median_year_uptime, 4),
                    "best_year_uptime_pct": round(best_year_uptime, 4),
                    "solar_offset_pct": round(mid_offset, 4),
                    "curtailment_pct": round(mid_curtailment, 4),
                    "grid_fallback_kwh_year": round(mid_fallback, 3),
                    "payback_years": (
                        round(payback_years, 2) if payback_years is not None else None
                    ),
                }
            )

    return results
