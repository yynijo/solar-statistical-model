"""CLI entrypoint and argument validation for the solar sizing pipeline."""

from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path
from typing import Any

from solar_pipeline.config import (
    ConfigError,
    compute_simulation_fingerprint,
    load_site_config,
)
from solar_pipeline.ingest import load_irradiance_csv
from solar_pipeline.pareto import (
    METRICS_REGISTRY,
    extract_pareto_frontier,
    filter_feasible_designs,
    select_milestone_designs,
    select_target_design,
)
from solar_pipeline.report import generate_html_report, load_embedded_report_data
from solar_pipeline.simulate import run_grid_simulation, simulate_single_design
from solar_pipeline.validate import compute_annual_climate_stats, run_holdout_backtest
from solar_pipeline.visualize import (
    render_battery_stress_chart,
    render_climate_and_backtest_chart,
    render_pareto_chart,
)

LOGGER = logging.getLogger("solar_pipeline")


def _positive_float(raw: str) -> float:
    val = float(raw)
    if val <= 0.0:
        raise argparse.ArgumentTypeError(f"Value must be > 0 (got {raw})")
    return val


def _uptime_pct(raw: str) -> float:
    val = float(raw)
    if val < 0.0 or val > 100.0:
        raise argparse.ArgumentTypeError(f"Uptime must be in [0, 100] (got {raw})")
    return val


def build_arg_parser() -> argparse.ArgumentParser:
    """Build and return the pipeline CLI argument parser (8 supported flags)."""
    metric_choices = sorted(METRICS_REGISTRY.keys())
    parser = argparse.ArgumentParser(
        prog="python -m solar_pipeline",
        description="Hourly solar PV & battery sizing pipeline producing a clickable HTML report.",
    )
    parser.add_argument(
        "--config",
        required=True,
        help="Path to site YAML file (e.g. configs/terban_rt22.yaml)",
    )
    parser.add_argument(
        "--x-metric",
        choices=metric_choices,
        default=None,
        help="Override Pareto X-axis metric",
    )
    parser.add_argument(
        "--y-metric",
        choices=metric_choices,
        default=None,
        help="Override Pareto Y-axis metric",
    )
    parser.add_argument(
        "--max-roof-area",
        type=_positive_float,
        default=None,
        help="Override maximum roof area constraint in m^2",
    )
    parser.add_argument(
        "--max-capex",
        type=_positive_float,
        default=None,
        help="Maximum CAPEX budget cap (local currency)",
    )
    parser.add_argument(
        "--min-uptime",
        type=_uptime_pct,
        default=None,
        help="Minimum overall uptime threshold (0-100)",
    )
    parser.add_argument(
        "--replot-only",
        action="store_true",
        help="Re-filter embedded grid data in site_report.html and rebuild without re-simulating",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Print detailed stage metrics and timings",
    )
    return parser


def _configure_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(level=level, format="%(message)s", force=True)
    # Silence noisy third-party font/PNG debug logs when --verbose is active
    logging.getLogger("matplotlib").setLevel(logging.WARNING)
    logging.getLogger("PIL").setLevel(logging.WARNING)


def _run_pipeline(args: argparse.Namespace) -> int:
    t_total_start = time.perf_counter()
    config = load_site_config(args.config)
    sim_fingerprint = compute_simulation_fingerprint(config)

    output_dir = Path("outputs") / config.site.id
    report_path = output_dir / "site_report.html"

    x_metric = args.x_metric or config.pareto.x_metric
    y_metric = args.y_metric or config.pareto.y_metric
    max_roof = (
        args.max_roof_area
        if args.max_roof_area is not None
        else config.system_assumptions.max_roof_area_m2
    )
    max_capex = args.max_capex
    min_uptime = args.min_uptime
    target_uptime_pct = config.search_grid.target_uptime * 100.0
    e_mid = config.system_assumptions.efficiency_e_range[1]

    timings: dict[str, float] = {}
    cached_trace: dict[str, Any] | None = None
    ingest_res = None
    stale_warning: str | None = None

    if args.replot_only:
        t0 = time.perf_counter()
        embedded = load_embedded_report_data(report_path)
        qc_summary = embedded["qc_summary"]
        annual_stats = embedded["annual_stats"]
        backtest = embedded["backtest"]
        grid_results = embedded["grid_results"]
        cached_trace = embedded.get("cached_trace")
        cached_fp = embedded.get("simulation_fingerprint")
        if cached_fp and cached_fp != sim_fingerprint:
            stale_warning = (
                "Notice: YAML simulation settings changed since the cached run "
                f"(cached={cached_fp}, current={sim_fingerprint}). Re-run without "
                "--replot-only to refresh simulation results."
            )
            LOGGER.warning(stale_warning)
        timings["load_embedded_html"] = round(time.perf_counter() - t0, 4)
    else:
        t0 = time.perf_counter()
        ingest_res = load_irradiance_csv(config.site.irradiance_csv)
        qc_summary = ingest_res.qc_summary
        timings["stage0_ingest"] = round(time.perf_counter() - t0, 4)

        t0 = time.perf_counter()
        annual_stats = compute_annual_climate_stats(ingest_res)
        backtest_obj = run_holdout_backtest(ingest_res, config)
        backtest = backtest_obj.to_dict()
        timings["stage1_validate"] = round(time.perf_counter() - t0, 4)

        t0 = time.perf_counter()
        grid_results = run_grid_simulation(ingest_res, config)
        timings["stage2_simulate"] = round(time.perf_counter() - t0, 4)

    t0 = time.perf_counter()
    feasible = filter_feasible_designs(
        grid_results,
        max_roof_area_m2=max_roof,
        max_capex=max_capex,
        min_uptime=min_uptime,
    )
    pareto = extract_pareto_frontier(feasible, x_metric, y_metric)
    milestones = select_milestone_designs(feasible, target_uptime_pct)
    target_design = select_target_design(feasible, target_uptime_pct)
    timings["stage3_pareto"] = round(time.perf_counter() - t0, 4)

    # Prepare worst-year battery trace for the target design
    if target_design is not None:
        need_recompute = (
            cached_trace is None
            or cached_trace.get("pv_wp") != target_design["pv_wp"]
            or cached_trace.get("battery_wh") != target_design["battery_wh"]
        )
        if need_recompute:
            if ingest_res is None and Path(config.site.irradiance_csv).exists():
                ingest_res = load_irradiance_csv(config.site.irradiance_csv)
            if ingest_res is not None:
                trace_sim = simulate_single_design(
                    ingest_res.irradiance_wh_m2,
                    ingest_res.hours,
                    ingest_res.years,
                    config.demand.daily_load_wh,
                    config.demand.hourly_weights,
                    target_design["pv_wp"],
                    target_design["battery_wh"],
                    e_mid,
                    ingest_res.complete_years,
                    config.costs.grid_tariff_per_kwh,
                    return_trace=True,
                )
                worst_yr = target_design.get("worst_year")
                yr_trace: list[float] = []
                yr_outages: list[bool] = []
                yr_years: list[int] = []
                if trace_sim.battery_trace_wh and trace_sim.outage_hours:
                    for idx, yr in enumerate(ingest_res.years):
                        if worst_yr is None or yr == worst_yr:
                            yr_trace.append(round(trace_sim.battery_trace_wh[idx], 2))
                            yr_outages.append(trace_sim.outage_hours[idx])
                            yr_years.append(yr)
                cached_trace = {
                    "pv_wp": target_design["pv_wp"],
                    "battery_wh": target_design["battery_wh"],
                    "worst_year": worst_yr,
                    "battery_trace_wh": yr_trace,
                    "outage_hours": yr_outages,
                    "years": yr_years,
                }

    t0 = time.perf_counter()
    charts: dict[str, str | None] = {
        "climate": render_climate_and_backtest_chart(annual_stats, backtest),
        "pareto": render_pareto_chart(
            feasible,
            pareto,
            x_metric,
            y_metric,
            config.pareto.show_uncertainty_band,
            target_uptime_pct,
            target_design=target_design,
        ),
        "battery": (
            render_battery_stress_chart(
                cached_trace["battery_trace_wh"],
                cached_trace["outage_hours"],
                cached_trace["years"],
                target_design,
                cached_trace.get("worst_year"),
            )
            if target_design is not None and cached_trace and cached_trace.get("battery_trace_wh")
            else None
        ),
    }
    timings["stage4_visualize"] = round(time.perf_counter() - t0, 4)
    timings["total_sec"] = round(time.perf_counter() - t_total_start, 4)

    t0 = time.perf_counter()
    generate_html_report(
        output_path=report_path,
        config_dict=config.to_dict(),
        qc_summary=qc_summary,
        annual_stats=annual_stats,
        backtest=backtest,
        grid_results=grid_results,
        feasible_designs=feasible,
        pareto_designs=pareto,
        milestone_designs=milestones,
        target_design=target_design,
        x_metric=x_metric,
        y_metric=y_metric,
        active_filters={
            "max_roof_area_m2": max_roof,
            "max_capex": max_capex,
            "min_uptime": min_uptime,
        },
        charts=charts,
        timings_sec=timings,
        cached_trace=cached_trace,
        simulation_fingerprint=sim_fingerprint,
        stale_warning=stale_warning,
    )
    timings["stage5_report"] = round(time.perf_counter() - t0, 4)
    timings["total_sec"] = round(time.perf_counter() - t_total_start, 4)

    LOGGER.info("Report written: %s", report_path)
    LOGGER.info("Weather verdict: %s", backtest.get("message"))
    if target_design:
        LOGGER.info(
            "Target design (>=%.1f%%): %s Wp PV, %s Wh Battery, CAPEX %s, "
            "Uptime %.2f%% [%.2f..%.2f]%%, Worst year %.2f%%",
            target_uptime_pct,
            target_design["pv_wp"],
            target_design["battery_wh"],
            f"{target_design['capex']:,.0f}",
            target_design["uptime_pct"],
            target_design["uptime_low_e_pct"],
            target_design["uptime_high_e_pct"],
            target_design["worst_year_uptime_pct"],
        )
    else:
        LOGGER.warning("No feasible designs matched the active constraints.")

    LOGGER.debug("QC Summary: %s", qc_summary)
    LOGGER.debug("Feasible: %d / %d | Pareto: %d", len(feasible), len(grid_results), len(pareto))
    LOGGER.debug("Stage timings (sec): %s", timings)
    return 0


def main(argv: list[str] | None = None) -> int:
    """Parse CLI args, run the pipeline, and return a clean exit code."""
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    _configure_logging(args.verbose)
    try:
        return _run_pipeline(args)
    except (FileNotFoundError, ConfigError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
