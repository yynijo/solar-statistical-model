"""Tests for Stage 3 Pareto frontier, CLI argument validation, and HTML-only output."""

from pathlib import Path

import pytest

from solar_pipeline.cli import build_arg_parser, main
from solar_pipeline.pareto import (
    METRICS_REGISTRY,
    extract_pareto_frontier,
    filter_feasible_designs,
)


def _sample_grid() -> list[dict]:
    return [
        {
            "pv_wp": 600,
            "battery_wh": 1200,
            "battery_ah": 100.0,
            "roof_area_m2": 3.75,
            "capex": 5_630_400.0,
            "uptime_pct": 88.0,
            "uptime_low_e_pct": 85.0,
            "uptime_high_e_pct": 90.0,
            "worst_year": 2022,
            "worst_year_uptime_pct": 81.0,
            "median_year_uptime_pct": 88.0,
            "best_year_uptime_pct": 92.0,
            "solar_offset_pct": 86.0,
            "curtailment_pct": 12.0,
            "grid_fallback_kwh_year": 150.0,
            "payback_years": 4.1,
        },
        {
            "pv_wp": 1000,
            "battery_wh": 3600,
            "battery_ah": 300.0,
            "roof_area_m2": 6.25,
            "capex": 12_691_200.0,
            "uptime_pct": 99.1,
            "uptime_low_e_pct": 98.5,
            "uptime_high_e_pct": 99.6,
            "worst_year": 2022,
            "worst_year_uptime_pct": 97.2,
            "median_year_uptime_pct": 99.2,
            "best_year_uptime_pct": 100.0,
            "solar_offset_pct": 99.0,
            "curtailment_pct": 30.0,
            "grid_fallback_kwh_year": 10.5,
            "payback_years": 8.0,
        },
        {
            # Strictly dominated by (1000, 3600) on capex & uptime
            "pv_wp": 1200,
            "battery_wh": 4200,
            "battery_ah": 350.0,
            "roof_area_m2": 7.5,
            "capex": 14_981_400.0,
            "uptime_pct": 98.9,
            "uptime_low_e_pct": 98.1,
            "uptime_high_e_pct": 99.4,
            "worst_year": 2022,
            "worst_year_uptime_pct": 96.8,
            "median_year_uptime_pct": 98.9,
            "best_year_uptime_pct": 99.8,
            "solar_offset_pct": 98.7,
            "curtailment_pct": 35.0,
            "grid_fallback_kwh_year": 14.0,
            "payback_years": 9.5,
        },
    ]


def test_pareto_all_metrics_and_filters() -> None:
    grid = _sample_grid()
    filtered = filter_feasible_designs(grid, max_roof_area_m2=6.5, max_capex=13_000_000.0, min_uptime=90.0)
    assert len(filtered) == 1
    assert filtered[0]["pv_wp"] == 1000

    # Verify non-dominated extraction works across every registered metric pair
    for x_key in METRICS_REGISTRY:
        for y_key in METRICS_REGISTRY:
            if x_key == y_key:
                continue
            frontier = extract_pareto_frontier(grid, x_key, y_key)
            assert len(frontier) >= 1
            # Strictly dominated (1200, 4200) should never beat (1000, 3600)
            assert all(r["pv_wp"] != 1200 for r in frontier)


def test_build_arg_parser_validation() -> None:
    parser = build_arg_parser()
    parsed = parser.parse_args(
        [
            "--config",
            "configs/terban_rt22.yaml",
            "--x-metric",
            "roof_area_m2",
            "--y-metric",
            "worst_year_uptime_pct",
            "--max-roof-area",
            "8.0",
            "--replot-only",
        ]
    )
    assert parsed.x_metric == "roof_area_m2"
    assert parsed.y_metric == "worst_year_uptime_pct"
    assert parsed.max_roof_area == 8.0
    assert parsed.replot_only is True

    with pytest.raises(SystemExit):
        parser.parse_args(["--config", "a.yaml", "--x-metric", "nonexistent_metric"])
    with pytest.raises(SystemExit):
        parser.parse_args(["--config", "a.yaml", "--min-uptime", "120"])
    with pytest.raises(SystemExit):
        parser.parse_args(["--config", "a.yaml", "--output-dir", "tmp_out"])
    with pytest.raises(SystemExit):
        parser.parse_args(["--config", "a.yaml", "--skip-plots"])


def test_end_to_end_html_only_and_replot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    # Build tiny synthetic irradiance CSV + YAML config
    csv_path = tmp_path / "mini.csv"
    lines = ["YEAR,MO,DY,HR,ALLSKY_SFC_SW_DWN"]
    for yr in (2020, 2021):
        for m, d_max in [(1, 31), (2, 28)]:
            for d in range(1, d_max + 1):
                for h in range(24):
                    lines.append(f"{yr},{m},{d},{h},{700.0 if 9 <= h <= 15 else 0.0}")
    csv_path.write_text("\n".join(lines), encoding="utf-8")

    cfg_path = tmp_path / "site.yaml"
    cfg_path.write_text(
        f"""
site:
  id: "mini"
  name: "Mini Test Site"
  irradiance_csv: "{csv_path.as_posix()}"
demand:
  daily_load_wh: 2000.0
  load_schedule: "daytime_shifted"
  hourly_weights: null
system_assumptions:
  efficiency_e_range: [0.70, 0.75, 0.80]
  panel_stc_efficiency: 0.16
  max_roof_area_m2: 12.0
  system_voltage: 12.0
costs:
  pv_cost_per_wp: 5000.0
  battery_cost_per_wh: 2000.0
  grid_tariff_per_kwh: 1400.0
search_grid:
  pv_wp_range: [400, 1200, 400]
  battery_wh_range: [1200, 2400, 1200]
  target_uptime: 0.99
weather_validation:
  holdout_years: 1
pareto:
  x_metric: "capex"
  y_metric: "uptime_pct"
  show_uncertainty_band: true
""",
        encoding="utf-8",
    )

    out_dir = tmp_path / "outputs" / "mini"
    rc1 = main(["--config", str(cfg_path)])
    assert rc1 == 0

    files = [p.name for p in out_dir.iterdir()]
    assert files == ["site_report.html"]

    # Replot with swapped axes and tightened roof constraint without CSV re-read
    rc2 = main(
        [
            "--config",
            str(cfg_path),
            "--x-metric",
            "roof_area_m2",
            "--y-metric",
            "worst_year_uptime_pct",
            "--max-roof-area",
            "5.0",
            "--replot-only",
        ]
    )
    assert rc2 == 0
    assert [p.name for p in out_dir.iterdir()] == ["site_report.html"]
    html_text = (out_dir / "site_report.html").read_text(encoding="utf-8")
    assert "Panel Roof Area vs. Worst-Year Uptime" in html_text
    assert "data:image/png;base64," in html_text


def test_html_script_injection_safe_and_replot_stale_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    csv_path = tmp_path / "mini.csv"
    lines = ["YEAR,MO,DY,HR,ALLSKY_SFC_SW_DWN"]
    for yr in (2020, 2021):
        for m, d_max in [(1, 31), (2, 28)]:
            for d in range(1, d_max + 1):
                for h in range(24):
                    lines.append(f"{yr},{m},{d},{h},{700.0 if 9 <= h <= 15 else 0.0}")
    csv_path.write_text("\n".join(lines), encoding="utf-8")

    cfg_path = tmp_path / "site.yaml"
    yaml_tpl = """
site:
  id: "xss"
  name: "Site </script><script>alert(1)</script>"
  irradiance_csv: "{csv}"
demand:
  daily_load_wh: {load}
  load_schedule: "daytime_shifted"
  hourly_weights: null
system_assumptions:
  efficiency_e_range: [0.70, 0.75, 0.80]
  panel_stc_efficiency: 0.16
  max_roof_area_m2: 12.0
  system_voltage: 12.0
costs:
  pv_cost_per_wp: 5000.0
  battery_cost_per_wh: 2000.0
  grid_tariff_per_kwh: 1400.0
search_grid:
  pv_wp_range: [400, 1200, 400]
  battery_wh_range: [1200, 2400, 1200]
  target_uptime: 0.99
weather_validation:
  holdout_years: 1
pareto:
  x_metric: "capex"
  y_metric: "uptime_pct"
  show_uncertainty_band: true
"""
    cfg_path.write_text(yaml_tpl.format(csv=csv_path.as_posix(), load="2000.0"), encoding="utf-8")
    assert main(["--config", str(cfg_path)]) == 0

    report_file = tmp_path / "outputs" / "xss" / "site_report.html"
    content1 = report_file.read_text(encoding="utf-8")
    assert "<script>alert(1)</script>" not in content1

    # Change daily_load_wh in YAML and run --replot-only -> stale banner should appear
    cfg_path.write_text(yaml_tpl.format(csv=csv_path.as_posix(), load="3500.0"), encoding="utf-8")
    assert main(["--config", str(cfg_path), "--replot-only"]) == 0
    content2 = report_file.read_text(encoding="utf-8")
    assert "YAML simulation settings changed since the cached run" in content2
