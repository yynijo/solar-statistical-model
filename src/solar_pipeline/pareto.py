"""Stage 3: Configurable multi-objective Pareto frontier extraction and design filters."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class MetricSpec:
    key: str
    label: str
    unit: str
    direction: str  # "min" or "max"


METRICS_REGISTRY: dict[str, MetricSpec] = {
    "uptime_pct": MetricSpec("uptime_pct", "Overall Uptime (e=mid)", "%", "max"),
    "capex": MetricSpec("capex", "System CAPEX", "Currency", "min"),
    "worst_year_uptime_pct": MetricSpec(
        "worst_year_uptime_pct", "Worst-Year Uptime", "%", "max"
    ),
    "solar_offset_pct": MetricSpec("solar_offset_pct", "Solar Energy Offset", "%", "max"),
    "payback_years": MetricSpec("payback_years", "Simple Payback", "Years", "min"),
    "roof_area_m2": MetricSpec("roof_area_m2", "Panel Roof Area", "m²", "min"),
    "grid_fallback_kwh_year": MetricSpec(
        "grid_fallback_kwh_year", "Grid Fallback Energy", "kWh/yr", "min"
    ),
}


def get_metric_spec(metric_key: str) -> MetricSpec:
    """Return MetricSpec or raise ValueError for unknown metric keys."""
    if metric_key not in METRICS_REGISTRY:
        valid = ", ".join(sorted(METRICS_REGISTRY.keys()))
        raise ValueError(f"Unknown metric '{metric_key}'. Valid metrics: {valid}")
    return METRICS_REGISTRY[metric_key]


def filter_feasible_designs(
    grid_results: list[dict[str, Any]],
    max_roof_area_m2: float | None = None,
    max_capex: float | None = None,
    min_uptime: float | None = None,
) -> list[dict[str, Any]]:
    """Filter candidate designs using explicit roof, budget, and uptime limits."""
    feasible: list[dict[str, Any]] = []
    for row in grid_results:
        if max_roof_area_m2 is not None and row["roof_area_m2"] > max_roof_area_m2 + 1e-9:
            continue
        if max_capex is not None and row["capex"] > max_capex + 1e-9:
            continue
        if min_uptime is not None and row["uptime_pct"] < min_uptime - 1e-9:
            continue
        feasible.append(row)
    return feasible


def _is_better_or_equal(val_a: float, val_b: float, direction: str) -> bool:
    if direction == "min":
        return val_a <= val_b + 1e-12
    return val_a >= val_b - 1e-12


def _is_strictly_better(val_a: float, val_b: float, direction: str) -> bool:
    if direction == "min":
        return val_a < val_b - 1e-12
    return val_a > val_b + 1e-12


def extract_pareto_frontier(
    feasible: list[dict[str, Any]],
    x_metric: str,
    y_metric: str,
) -> list[dict[str, Any]]:
    """Extract non-dominated designs for (x_metric, y_metric), sorted by x_metric."""
    x_spec = get_metric_spec(x_metric)
    y_spec = get_metric_spec(y_metric)

    valid_rows = [
        row
        for row in feasible
        if row.get(x_metric) is not None and row.get(y_metric) is not None
    ]

    frontier: list[dict[str, Any]] = []
    for idx_a, row_a in enumerate(valid_rows):
        ax = float(row_a[x_metric])
        ay = float(row_a[y_metric])
        dominated = False

        for idx_b, row_b in enumerate(valid_rows):
            if idx_a == idx_b:
                continue
            bx = float(row_b[x_metric])
            by = float(row_b[y_metric])

            both_at_least_as_good = _is_better_or_equal(
                bx, ax, x_spec.direction
            ) and _is_better_or_equal(by, ay, y_spec.direction)
            one_strictly_better = _is_strictly_better(
                bx, ax, x_spec.direction
            ) or _is_strictly_better(by, ay, y_spec.direction)

            if both_at_least_as_good and one_strictly_better:
                dominated = True
                break

        if not dominated:
            frontier.append(row_a)

    frontier.sort(key=lambda r: (float(r[x_metric]), float(r[y_metric])))
    return frontier


def select_target_design(
    feasible: list[dict[str, Any]],
    target_uptime_pct: float,
) -> dict[str, Any] | None:
    """Return lowest-CAPEX feasible design meeting target_uptime_pct (or best fallback)."""
    if not feasible:
        return None

    meeting = [row for row in feasible if row["uptime_pct"] >= target_uptime_pct - 1e-9]
    if meeting:
        return min(meeting, key=lambda r: (r["capex"], -r["uptime_pct"]))

    return max(feasible, key=lambda r: (r["uptime_pct"], -r["capex"]))


def select_milestone_designs(
    feasible: list[dict[str, Any]],
    target_uptime_pct: float,
) -> list[dict[str, Any]]:
    """Select lowest-CAPEX feasible designs at key uptime milestones."""
    if not feasible:
        return []

    thresholds = [
        (95.0, "95.0% Uptime"),
        (round(target_uptime_pct, 2), f"{target_uptime_pct:.1f}% Target"),
        (99.5, "99.5% Uptime"),
        (100.0, "100.0% Uptime"),
    ]
    # Deduplicate threshold values while preserving meaningful labels
    grouped: dict[tuple[int, int], dict[str, Any]] = {}
    order: list[tuple[int, int]] = []

    for thresh, label in thresholds:
        meeting = [row for row in feasible if row["uptime_pct"] >= thresh - 1e-9]
        if not meeting:
            continue
        best = min(meeting, key=lambda r: (r["capex"], -r["uptime_pct"]))
        key = (int(best["pv_wp"]), int(best["battery_wh"]))
        if key not in grouped:
            copy_row = dict(best)
            copy_row["milestone_label"] = label
            grouped[key] = copy_row
            order.append(key)
        else:
            existing = grouped[key]["milestone_label"]
            if label not in existing:
                grouped[key]["milestone_label"] = f"{existing} / {label}"

    return [grouped[k] for k in order]
