"""Tests for YAML site configuration validation and fingerprinting (config.py)."""

from pathlib import Path

import pytest

from solar_pipeline.config import (
    ConfigError,
    compute_simulation_fingerprint,
    load_site_config,
    resolve_hourly_weights,
)


def _base_yaml(csv_path: str, **overrides: str) -> str:
    site_id = overrides.get("site_id", "valid_site")
    daily_load = overrides.get("daily_load_wh", "3000.0")
    e_range = overrides.get("e_range", "[0.70, 0.75, 0.80]")
    x_metric = overrides.get("x_metric", "capex")
    max_roof = overrides.get("max_roof_area_m2", "12.0")
    return f"""
site:
  id: "{site_id}"
  name: "Test Site"
  irradiance_csv: "{csv_path}"
demand:
  daily_load_wh: {daily_load}
  load_schedule: "daytime_shifted"
  hourly_weights: null
system_assumptions:
  efficiency_e_range: {e_range}
  panel_stc_efficiency: 0.16
  max_roof_area_m2: {max_roof}
  system_voltage: 12.0
costs:
  pv_cost_per_wp: 5250.0
  battery_cost_per_wh: 2067.0
  grid_tariff_per_kwh: 1444.70
search_grid:
  pv_wp_range: [400, 1200, 400]
  battery_wh_range: [1200, 2400, 1200]
  target_uptime: 0.99
weather_validation:
  holdout_years: 2
pareto:
  x_metric: "{x_metric}"
  y_metric: "uptime_pct"
  show_uncertainty_band: true
"""


def test_config_rejects_invalid_fields(tmp_path: Path) -> None:
    bad_id = tmp_path / "bad_id.yaml"
    bad_id.write_text(_base_yaml("x.csv", site_id="../evil"), encoding="utf-8")
    with pytest.raises(ConfigError):
        load_site_config(bad_id)

    bad_load = tmp_path / "bad_load.yaml"
    bad_load.write_text(_base_yaml("x.csv", daily_load_wh="-100"), encoding="utf-8")
    with pytest.raises(ConfigError):
        load_site_config(bad_load)

    bad_eff = tmp_path / "bad_eff.yaml"
    bad_eff.write_text(_base_yaml("x.csv", e_range="[0.75, 0.75, 0.80]"), encoding="utf-8")
    with pytest.raises(ConfigError):
        load_site_config(bad_eff)

    bad_metric = tmp_path / "bad_metric.yaml"
    bad_metric.write_text(_base_yaml("x.csv", x_metric="not_a_metric"), encoding="utf-8")
    with pytest.raises(ConfigError):
        load_site_config(bad_metric)

    missing_section = tmp_path / "missing.yaml"
    missing_section.write_text("site:\n  id: a\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_site_config(missing_section)


def test_custom_weights_validation() -> None:
    with pytest.raises(ConfigError):
        resolve_hourly_weights("custom", [0.1] * 24)
    with pytest.raises(ConfigError):
        resolve_hourly_weights("custom", [-0.1] + [1.1 / 23.0] * 23)


def test_fingerprint_ignores_roof_limit_only(tmp_path: Path) -> None:
    p1 = tmp_path / "c1.yaml"
    p2 = tmp_path / "c2.yaml"
    p3 = tmp_path / "c3.yaml"
    p1.write_text(_base_yaml("x.csv", max_roof_area_m2="12.0"), encoding="utf-8")
    p2.write_text(_base_yaml("x.csv", max_roof_area_m2="8.0"), encoding="utf-8")
    p3.write_text(_base_yaml("x.csv", daily_load_wh="3500.0"), encoding="utf-8")

    fp1 = compute_simulation_fingerprint(load_site_config(p1))
    fp2 = compute_simulation_fingerprint(load_site_config(p2))
    fp3 = compute_simulation_fingerprint(load_site_config(p3))

    assert fp1 == fp2
    assert fp1 != fp3
