"""Site YAML configuration loader, validation, dataclasses, and load schedules."""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import yaml

from solar_pipeline.pareto import get_metric_spec

_SITE_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")


class ConfigError(ValueError):
    """Raised when a site YAML configuration is missing fields or has invalid values."""


@dataclass(frozen=True)
class SiteInfo:
    id: str
    name: str
    irradiance_csv: str


@dataclass(frozen=True)
class DemandConfig:
    daily_load_wh: float
    load_schedule: str
    hourly_weights: list[float]


@dataclass(frozen=True)
class SystemAssumptions:
    efficiency_e_range: list[float]
    panel_stc_efficiency: float
    max_roof_area_m2: float | None
    system_voltage: float


@dataclass(frozen=True)
class CostConfig:
    pv_cost_per_wp: float
    battery_cost_per_wh: float
    grid_tariff_per_kwh: float


@dataclass(frozen=True)
class SearchGridConfig:
    pv_wp_range: list[int]
    battery_wh_range: list[int]
    target_uptime: float


@dataclass(frozen=True)
class WeatherValidationConfig:
    holdout_years: int


@dataclass(frozen=True)
class ParetoConfig:
    x_metric: str
    y_metric: str
    show_uncertainty_band: bool


@dataclass(frozen=True)
class SiteConfig:
    site: SiteInfo
    demand: DemandConfig
    system_assumptions: SystemAssumptions
    costs: CostConfig
    search_grid: SearchGridConfig
    weather_validation: WeatherValidationConfig
    pareto: ParetoConfig
    config_path: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Serialize configuration to a plain JSON-friendly dictionary."""
        return asdict(self)


def resolve_hourly_weights(
    load_schedule: str,
    custom_weights: list[float] | None = None,
) -> list[float]:
    """Return 24 hourly load fractions summing to 1.0 for the named schedule."""
    schedule = load_schedule.strip().lower()

    if schedule == "uniform":
        return [1.0 / 24.0] * 24

    if schedule == "daytime_shifted":
        # 4 peak daytime hours (10:00-13:59), matching a 750 W x 4 hr daytime pump
        weights = [0.0] * 24
        for hour in (10, 11, 12, 13):
            weights[hour] = 0.25
        return weights

    if schedule == "night_heavy":
        # Evening peak (18:00-21:59 = 80%) plus overnight base load (22:00-05:59 = 20%)
        weights = [0.0] * 24
        for hour in (18, 19, 20, 21):
            weights[hour] = 0.20
        for hour in (22, 23, 0, 1, 2, 3, 4, 5):
            weights[hour] = 0.025
        return weights

    if schedule == "custom":
        if not custom_weights or len(custom_weights) != 24:
            raise ConfigError("custom load_schedule requires 24 hourly_weights")
        parsed: list[float] = []
        for w in custom_weights:
            try:
                val = float(w)
            except (TypeError, ValueError) as exc:
                raise ConfigError(f"Invalid hourly weight: {w}") from exc
            if not math.isfinite(val) or val < 0.0:
                raise ConfigError("hourly_weights must be finite and non-negative")
            parsed.append(val)
        total = sum(parsed)
        if abs(total - 1.0) > 1e-6:
            raise ConfigError(f"hourly_weights must sum to 1.0 (got {total:.6f})")
        return parsed

    raise ConfigError(
        f"Unsupported load_schedule '{load_schedule}'. "
        "Choose from: uniform, daytime_shifted, night_heavy, custom."
    )


def resolve_data_path(raw_path: str, config_file: Path) -> Path:
    """Resolve an input file path cleanly from CWD, config dir, or repo root."""
    candidate = Path(raw_path)
    if candidate.is_absolute():
        return candidate

    search_roots = [
        Path.cwd(),
        config_file.resolve().parent,
        config_file.resolve().parent.parent,
    ]
    for root in search_roots:
        resolved = (root / candidate).resolve()
        if resolved.exists():
            return resolved

    return (Path.cwd() / candidate).resolve()


def _require_section(raw: dict[str, Any], section: str) -> dict[str, Any]:
    val = raw.get(section)
    if not isinstance(val, dict):
        raise ConfigError(f"Missing or invalid config section: '{section}'")
    return val


def _require_key(section_dict: dict[str, Any], section: str, key: str) -> Any:
    if key not in section_dict:
        raise ConfigError(f"Missing required config key: '{section}.{key}'")
    return section_dict[key]


def _finite_float(value: Any, name: str) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"'{name}' must be numeric (got {value!r})") from exc
    if not math.isfinite(num):
        raise ConfigError(f"'{name}' must be finite (got {value!r})")
    return num


def _validate_range(values: Any, name: str) -> list[int]:
    if not isinstance(values, (list, tuple)) or len(values) != 3:
        raise ConfigError(f"'{name}' must be a 3-element list [min, max, step]")
    try:
        lo, hi, step = int(values[0]), int(values[1]), int(values[2])
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"'{name}' elements must be integers (got {values!r})") from exc
    if lo <= 0 or hi < lo or step <= 0:
        raise ConfigError(f"Invalid range for '{name}': {[lo, hi, step]}")
    return [lo, hi, step]


def compute_simulation_fingerprint(config: SiteConfig) -> str:
    """Compute a short hash of simulation-affecting config inputs for --replot-only."""
    payload = {
        "irradiance_csv": Path(config.site.irradiance_csv).name,
        "demand": asdict(config.demand),
        "efficiency_e_range": config.system_assumptions.efficiency_e_range,
        "panel_stc_efficiency": config.system_assumptions.panel_stc_efficiency,
        "system_voltage": config.system_assumptions.system_voltage,
        "costs": asdict(config.costs),
        "search_grid": asdict(config.search_grid),
        "weather_validation": asdict(config.weather_validation),
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:16]


def load_site_config(yaml_path: str | Path) -> SiteConfig:
    """Load and strictly validate a site YAML configuration file."""
    cfg_file = Path(yaml_path)
    if not cfg_file.exists():
        raise FileNotFoundError(f"Config file not found: {cfg_file}")

    with cfg_file.open("r", encoding="utf-8") as handle:
        raw = yaml.safe_load(handle)

    if not isinstance(raw, dict):
        raise ConfigError(f"Invalid YAML root structure in {cfg_file}")

    site_raw = _require_section(raw, "site")
    demand_raw = _require_section(raw, "demand")
    sys_raw = _require_section(raw, "system_assumptions")
    costs_raw = _require_section(raw, "costs")
    grid_raw = _require_section(raw, "search_grid")
    val_raw = _require_section(raw, "weather_validation")
    pareto_raw = _require_section(raw, "pareto")

    site_id = str(_require_key(site_raw, "site", "id")).strip()
    if not site_id or not _SITE_ID_RE.match(site_id):
        raise ConfigError(
            f"'site.id' must match [A-Za-z0-9_-]+ without path separators (got {site_id!r})"
        )
    site_name = str(_require_key(site_raw, "site", "name")).strip()
    if not site_name:
        raise ConfigError("'site.name' must be a non-empty string")
    irr_raw = str(_require_key(site_raw, "site", "irradiance_csv")).strip()
    if not irr_raw:
        raise ConfigError("'site.irradiance_csv' must be a non-empty path")

    daily_load_wh = _finite_float(_require_key(demand_raw, "demand", "daily_load_wh"), "demand.daily_load_wh")
    if daily_load_wh <= 0.0:
        raise ConfigError("'demand.daily_load_wh' must be > 0")
    load_schedule = str(_require_key(demand_raw, "demand", "load_schedule"))
    weights = resolve_hourly_weights(load_schedule, demand_raw.get("hourly_weights"))

    e_raw = _require_key(sys_raw, "system_assumptions", "efficiency_e_range")
    if not isinstance(e_raw, (list, tuple)) or len(e_raw) != 3:
        raise ConfigError("'system_assumptions.efficiency_e_range' must have 3 elements")
    e_range = sorted(_finite_float(x, "system_assumptions.efficiency_e_range") for x in e_raw)
    if any(x <= 0.0 or x > 1.0 for x in e_range) or not (e_range[0] < e_range[1] < e_range[2]):
        raise ConfigError(
            "'system_assumptions.efficiency_e_range' must contain 3 distinct values in (0, 1]"
        )

    panel_eff = _finite_float(
        _require_key(sys_raw, "system_assumptions", "panel_stc_efficiency"),
        "system_assumptions.panel_stc_efficiency",
    )
    if panel_eff <= 0.0 or panel_eff > 1.0:
        raise ConfigError("'system_assumptions.panel_stc_efficiency' must be in (0, 1]")

    sys_voltage = _finite_float(
        _require_key(sys_raw, "system_assumptions", "system_voltage"),
        "system_assumptions.system_voltage",
    )
    if sys_voltage <= 0.0:
        raise ConfigError("'system_assumptions.system_voltage' must be > 0")

    max_roof = sys_raw.get("max_roof_area_m2")
    max_roof_val = (
        _finite_float(max_roof, "system_assumptions.max_roof_area_m2")
        if max_roof is not None
        else None
    )
    if max_roof_val is not None and max_roof_val <= 0.0:
        raise ConfigError("'system_assumptions.max_roof_area_m2' must be > 0 when set")

    pv_cost = _finite_float(_require_key(costs_raw, "costs", "pv_cost_per_wp"), "costs.pv_cost_per_wp")
    bat_cost = _finite_float(_require_key(costs_raw, "costs", "battery_cost_per_wh"), "costs.battery_cost_per_wh")
    tariff = _finite_float(_require_key(costs_raw, "costs", "grid_tariff_per_kwh"), "costs.grid_tariff_per_kwh")
    if pv_cost < 0.0 or bat_cost < 0.0 or tariff < 0.0:
        raise ConfigError("All cost fields must be >= 0")

    pv_range = _validate_range(_require_key(grid_raw, "search_grid", "pv_wp_range"), "search_grid.pv_wp_range")
    bat_range = _validate_range(_require_key(grid_raw, "search_grid", "battery_wh_range"), "search_grid.battery_wh_range")
    target_uptime = _finite_float(_require_key(grid_raw, "search_grid", "target_uptime"), "search_grid.target_uptime")
    if target_uptime <= 0.0 or target_uptime > 1.0:
        raise ConfigError("'search_grid.target_uptime' must be in (0, 1]")

    holdout_raw = _require_key(val_raw, "weather_validation", "holdout_years")
    try:
        holdout_years = int(holdout_raw)
    except (TypeError, ValueError) as exc:
        raise ConfigError("'weather_validation.holdout_years' must be an integer") from exc
    if holdout_years < 0:
        raise ConfigError("'weather_validation.holdout_years' must be >= 0")

    x_metric = str(_require_key(pareto_raw, "pareto", "x_metric")).strip()
    y_metric = str(_require_key(pareto_raw, "pareto", "y_metric")).strip()
    try:
        get_metric_spec(x_metric)
        get_metric_spec(y_metric)
    except ValueError as exc:
        raise ConfigError(str(exc)) from exc

    resolved_csv = resolve_data_path(irr_raw, cfg_file)

    return SiteConfig(
        site=SiteInfo(id=site_id, name=site_name, irradiance_csv=str(resolved_csv)),
        demand=DemandConfig(
            daily_load_wh=daily_load_wh,
            load_schedule=load_schedule,
            hourly_weights=weights,
        ),
        system_assumptions=SystemAssumptions(
            efficiency_e_range=e_range,
            panel_stc_efficiency=panel_eff,
            max_roof_area_m2=max_roof_val,
            system_voltage=sys_voltage,
        ),
        costs=CostConfig(
            pv_cost_per_wp=pv_cost,
            battery_cost_per_wh=bat_cost,
            grid_tariff_per_kwh=tariff,
        ),
        search_grid=SearchGridConfig(
            pv_wp_range=pv_range,
            battery_wh_range=bat_range,
            target_uptime=target_uptime,
        ),
        weather_validation=WeatherValidationConfig(holdout_years=holdout_years),
        pareto=ParetoConfig(
            x_metric=x_metric,
            y_metric=y_metric,
            show_uncertainty_band=bool(pareto_raw.get("show_uncertainty_band", True)),
        ),
        config_path=str(cfg_file.resolve()),
    )
