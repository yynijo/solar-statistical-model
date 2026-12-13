"""Single-file self-contained clickable HTML report generator and embedded data loader."""

from __future__ import annotations

import html
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from solar_pipeline.pareto import METRICS_REGISTRY, get_metric_spec


def _fmt_num(value: Any, decimals: int = 2, fallback: str = "N/A") -> str:
    if value is None:
        return fallback
    try:
        num = float(value)
    except (TypeError, ValueError):
        return fallback
    if decimals == 0:
        return f"{num:,.0f}"
    return f"{num:,.{decimals}f}"


def safe_json_for_html(payload: Any) -> str:
    """Serialize JSON safely for embedding inside an HTML <script> tag."""
    raw = json.dumps(payload, allow_nan=False, separators=(",", ":"))
    return raw.replace("</", "<\\/")


def atomic_write_text(path: str | Path, content: str, encoding: str = "utf-8") -> Path:
    """Write text atomically via a temp file in the target directory."""
    out_file = Path(path)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding=encoding,
            dir=out_file.parent,
            prefix=f".{out_file.stem}_",
            suffix=".tmp",
            delete=False,
        ) as tmp:
            tmp.write(content)
            tmp_path = tmp.name
        os.replace(tmp_path, out_file)
        tmp_path = None
        return out_file
    finally:
        if tmp_path is not None and os.path.exists(tmp_path):
            os.unlink(tmp_path)


def load_embedded_report_data(html_path: str | Path) -> dict[str, Any]:
    """Extract embedded simulation JSON payload from an existing site_report.html."""
    path = Path(html_path)
    if not path.exists():
        raise FileNotFoundError(
            f"Cannot run --replot-only because report does not exist: {path}"
        )

    text = path.read_text(encoding="utf-8")
    match = re.search(
        r'<script[^>]*id=["\']solar-pipeline-data["\'][^>]*>(.*?)</script>',
        text,
        flags=re.DOTALL | re.IGNORECASE,
    )
    if not match:
        raise ValueError(
            f"Embedded simulation payload not found inside {path}. Run full pipeline first."
        )

    raw_json = match.group(1).strip().replace("<\\/", "</")
    return json.loads(raw_json)


def generate_html_report(
    output_path: str | Path,
    config_dict: dict[str, Any],
    qc_summary: dict[str, Any],
    annual_stats: list[dict[str, Any]],
    backtest: dict[str, Any],
    grid_results: list[dict[str, Any]],
    feasible_designs: list[dict[str, Any]],
    pareto_designs: list[dict[str, Any]],
    milestone_designs: list[dict[str, Any]],
    target_design: dict[str, Any] | None,
    x_metric: str,
    y_metric: str,
    active_filters: dict[str, Any],
    charts: dict[str, str | None],
    timings_sec: dict[str, float],
    cached_trace: dict[str, Any] | None = None,
    simulation_fingerprint: str = "",
    stale_warning: str | None = None,
) -> Path:
    """Write a single self-contained clickable HTML report atomically to output_path."""
    site_name = html.escape(str(config_dict["site"]["name"]))
    site_id = html.escape(str(config_dict["site"]["id"]))
    x_spec = get_metric_spec(x_metric)
    y_spec = get_metric_spec(y_metric)
    e_low, e_mid, e_high = config_dict["system_assumptions"]["efficiency_e_range"]
    target_pct = float(config_dict["search_grid"]["target_uptime"]) * 100.0
    generated_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    bt_status = str(backtest.get("status", "skipped")).upper()
    if bt_status == "PASS":
        badge_cls = "badge-pass"
    elif bt_status == "WARNING":
        badge_cls = "badge-warn"
    else:
        badge_cls = "badge-neutral"

    alert_banners: list[str] = []
    if stale_warning:
        alert_banners.append(f'<div class="alert-banner">{html.escape(stale_warning)}</div>')
    if not feasible_designs:
        alert_banners.append(
            '<div class="alert-banner">No feasible designs satisfy the active roof/budget/uptime filters. '
            'Relax <code>--max-roof-area</code>, <code>--max-capex</code>, or <code>--min-uptime</code>.</div>'
        )
    alerts_html = "".join(alert_banners)

    milestone_rows_html = []
    for row in milestone_designs:
        milestone_rows_html.append(
            f"""<tr class="clickable-row" data-pv="{row['pv_wp']}" data-bat="{row['battery_wh']}">
                <td><strong>{html.escape(str(row.get('milestone_label', '')))}</strong></td>
                <td>{_fmt_num(row['capex'], 0)}</td>
                <td>{row['pv_wp']:,} Wp</td>
                <td>{_fmt_num(row['roof_area_m2'], 2)} m&sup2;</td>
                <td>{row['battery_wh']:,} Wh ({_fmt_num(row['battery_ah'], 0)} Ah)</td>
                <td><strong>{_fmt_num(row['uptime_pct'], 2)}%</strong></td>
                <td>[{_fmt_num(row['uptime_low_e_pct'], 2)}% .. {_fmt_num(row['uptime_high_e_pct'], 2)}%]</td>
                <td>{_fmt_num(row['worst_year_uptime_pct'], 2)}%</td>
                <td>{_fmt_num(row['payback_years'], 2)} yr</td>
            </tr>"""
        )
    if not milestone_rows_html:
        milestone_rows_html.append(
            '<tr><td colspan="9">No feasible designs satisfy the active constraints.</td></tr>'
        )

    pareto_rows_html = []
    for row in pareto_designs:
        pareto_rows_html.append(
            f"""<tr class="clickable-row" data-pv="{row['pv_wp']}" data-bat="{row['battery_wh']}">
                <td>{row['pv_wp']:,}</td>
                <td>{row['battery_wh']:,}</td>
                <td>{_fmt_num(row['battery_ah'], 0)}</td>
                <td>{_fmt_num(row['roof_area_m2'], 2)}</td>
                <td>{_fmt_num(row['capex'], 0)}</td>
                <td><strong>{_fmt_num(row['uptime_pct'], 2)}%</strong></td>
                <td>[{_fmt_num(row['uptime_low_e_pct'], 2)} .. {_fmt_num(row['uptime_high_e_pct'], 2)}]%</td>
                <td>{_fmt_num(row['worst_year_uptime_pct'], 2)}%</td>
                <td>{_fmt_num(row['solar_offset_pct'], 2)}%</td>
                <td>{_fmt_num(row['grid_fallback_kwh_year'], 1)}</td>
                <td>{_fmt_num(row['payback_years'], 2)}</td>
            </tr>"""
        )
    if not pareto_rows_html:
        pareto_rows_html.append(
            '<tr><td colspan="11">No Pareto designs found under current filters.</td></tr>'
        )

    def _chart_block(uri: str | None, alt: str) -> str:
        if not uri:
            return '<div class="empty-box">Chart unavailable for current filter selection.</div>'
        safe_alt = html.escape(alt)
        return (
            f'<div class="chart-wrap">'
            f'<img src="{uri}" alt="{safe_alt}" class="zoomable-chart" title="Click to zoom" />'
            f'<div class="chart-hint">Click chart to enlarge (press Esc or click anywhere to close)</div>'
            f"</div>"
        )

    climate_chart_html = _chart_block(charts.get("climate"), "Annual Sunlight and Holdout Backtest")
    pareto_chart_html = _chart_block(charts.get("pareto"), "Pareto Trade-Off Curve")
    battery_chart_html = _chart_block(charts.get("battery"), "Worst-Year Hourly Battery Trace")

    if target_design:
        target_headline = f"{target_design['pv_wp']:,} Wp PV / {target_design['battery_wh']:,} Wh"
        target_sub = (
            f"CAPEX {_fmt_num(target_design['capex'], 0)} &bull; "
            f"Uptime {_fmt_num(target_design['uptime_pct'], 2)}% "
            f"[{_fmt_num(target_design['uptime_low_e_pct'], 2)}..{_fmt_num(target_design['uptime_high_e_pct'], 2)}]% "
            f"&bull; Worst year {_fmt_num(target_design['worst_year_uptime_pct'], 2)}%"
        )
    else:
        target_headline = "No Feasible Design"
        target_sub = "Relax --max-roof-area, --max-capex, or --min-uptime filters."

    timing_items = "".join(
        f"<li><strong>{html.escape(stage)}:</strong> {secs:.4f} s</li>"
        for stage, secs in timings_sec.items()
    )

    weights = config_dict["demand"]["hourly_weights"]
    weights_cells = "".join(
        f"<tr><td>{hr:02d}:00</td><td>{weights[hr]*100:.1f}%</td><td>{config_dict['demand']['daily_load_wh']*weights[hr]:.1f} Wh</td></tr>"
        for hr in range(24)
        if weights[hr] > 0.0
    )

    # Store simulation data once inside the safe JSON block; JS filters feasible designs from it
    embedded_payload = {
        "config": config_dict,
        "qc_summary": qc_summary,
        "annual_stats": annual_stats,
        "backtest": backtest,
        "grid_results": grid_results,
        "active_filters": active_filters,
        "x_metric": x_metric,
        "y_metric": y_metric,
        "timings_sec": timings_sec,
        "cached_trace": cached_trace,
        "simulation_fingerprint": simulation_fingerprint,
        "metrics_meta": {
            k: {"label": v.label, "unit": v.unit, "direction": v.direction}
            for k, v in METRICS_REGISTRY.items()
        },
    }
    embedded_json_str = safe_json_for_html(embedded_payload)
    pareto_keys_json = safe_json_for_html(
        [f"{r['pv_wp']}:{r['battery_wh']}" for r in pareto_designs]
    )

    cfg_path_raw = str(config_dict.get("config_path", "")).strip()
    cfg_hint = (
        f"configs/{Path(cfg_path_raw).name}"
        if cfg_path_raw
        else f"configs/{site_id}.yaml"
    )
    replot_cmd = (
        f"python -m solar_pipeline --config {cfg_hint} "
        f"--x-metric {x_metric} --y-metric {y_metric} --replot-only"
    )

    html_doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{site_name} — Solar &amp; Battery Sizing Report</title>
<style>
  :root {{
    --bg: #f8fafc;
    --card: #ffffff;
    --text: #0f172a;
    --muted: #475569;
    --border: #e2e8f0;
    --accent: #0f766e;
    --accent-soft: #ccfbf1;
    --warn: #b45309;
    --warn-bg: #fef3c7;
    --pass: #15803d;
    --pass-bg: #dcfce7;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    background: var(--bg);
    color: var(--text);
    line-height: 1.5;
  }}
  .container {{ max-width: 1220px; margin: 0 auto; padding: 20px; }}
  header {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 20px 24px;
    margin-bottom: 18px;
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    gap: 16px;
    align-items: center;
  }}
  h1 {{ margin: 0 0 4px 0; font-size: 1.45rem; }}
  h2 {{ margin: 0 0 12px 0; font-size: 1.15rem; }}
  .subtitle {{ color: var(--muted); font-size: 0.92rem; }}
  .badge {{
    display: inline-block;
    padding: 6px 12px;
    border-radius: 999px;
    font-weight: 600;
    font-size: 0.85rem;
  }}
  .badge-pass {{ background: var(--pass-bg); color: var(--pass); }}
  .badge-warn {{ background: var(--warn-bg); color: var(--warn); }}
  .badge-neutral {{ background: #e2e8f0; color: #334155; }}
  .alert-banner {{
    background: var(--warn-bg);
    color: var(--warn);
    border: 1px solid #fcd34d;
    border-radius: 10px;
    padding: 12px 16px;
    margin-bottom: 16px;
    font-weight: 500;
  }}
  .kpi-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(230px, 1fr));
    gap: 14px;
    margin-bottom: 18px;
  }}
  .kpi-card {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 14px 16px;
  }}
  .kpi-label {{ font-size: 0.78rem; text-transform: uppercase; color: var(--muted); letter-spacing: 0.04em; }}
  .kpi-value {{ font-size: 1.25rem; font-weight: 700; margin: 4px 0; color: var(--accent); }}
  .kpi-sub {{ font-size: 0.84rem; color: var(--muted); }}
  .tabs {{
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    margin-bottom: 16px;
  }}
  .tab-btn {{
    border: 1px solid var(--border);
    background: var(--card);
    color: var(--text);
    padding: 9px 16px;
    border-radius: 8px;
    cursor: pointer;
    font-weight: 600;
    font-size: 0.9rem;
    transition: all 0.15s ease;
  }}
  .tab-btn:hover {{ border-color: var(--accent); color: var(--accent); }}
  .tab-btn.active {{
    background: var(--accent);
    color: #ffffff;
    border-color: var(--accent);
  }}
  .tab-panel {{ display: none; }}
  .tab-panel.active {{ display: block; }}
  .card {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 18px 20px;
    margin-bottom: 16px;
  }}
  .chart-wrap {{ text-align: center; }}
  .zoomable-chart {{
    max-width: 100%;
    height: auto;
    border-radius: 8px;
    cursor: zoom-in;
    border: 1px solid var(--border);
  }}
  .chart-hint {{ font-size: 0.8rem; color: var(--muted); margin-top: 6px; }}
  .empty-box {{
    padding: 28px;
    text-align: center;
    color: var(--muted);
    background: #f1f5f9;
    border-radius: 8px;
  }}
  .table-wrap {{ overflow-x: auto; }}
  table {{
    width: 100%;
    border-collapse: collapse;
    font-size: 0.88rem;
  }}
  th, td {{
    padding: 9px 10px;
    border-bottom: 1px solid var(--border);
    text-align: left;
    white-space: nowrap;
  }}
  th {{
    background: #f1f5f9;
    font-weight: 600;
    cursor: pointer;
    user-select: none;
  }}
  th:hover {{ background: #e2e8f0; }}
  tr.clickable-row {{ cursor: pointer; transition: background 0.1s; }}
  tr.clickable-row:hover {{ background: #f0fdfa; }}
  tr.selected-row {{ background: var(--accent-soft) !important; }}
  .inspector {{
    background: #f0fdfa;
    border: 1px solid #99f6e4;
    border-radius: 10px;
    padding: 14px 16px;
    margin-top: 14px;
    display: none;
  }}
  .inspector.visible {{ display: block; }}
  .inspector-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
    gap: 10px;
    margin-top: 8px;
  }}
  .controls {{
    display: flex;
    flex-wrap: wrap;
    gap: 12px;
    align-items: center;
    margin-bottom: 12px;
  }}
  .controls input, .controls select {{
    padding: 6px 10px;
    border: 1px solid var(--border);
    border-radius: 6px;
    font-size: 0.88rem;
  }}
  details {{
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 10px 14px;
    margin-top: 10px;
    background: #fcfcfd;
  }}
  summary {{ cursor: pointer; font-weight: 600; }}
  code {{
    background: #f1f5f9;
    padding: 2px 6px;
    border-radius: 4px;
    font-size: 0.85rem;
  }}
  .modal {{
    display: none;
    position: fixed;
    inset: 0;
    background: rgba(15, 23, 42, 0.82);
    z-index: 1000;
    align-items: center;
    justify-content: center;
    padding: 24px;
  }}
  .modal.open {{ display: flex; }}
  .modal img {{
    max-width: 96vw;
    max-height: 92vh;
    border-radius: 8px;
    background: #ffffff;
    cursor: zoom-out;
  }}
  .modal-close {{
    position: fixed;
    top: 16px;
    right: 22px;
    background: #ffffff;
    color: #0f172a;
    border: none;
    border-radius: 999px;
    width: 36px;
    height: 36px;
    font-size: 1.25rem;
    font-weight: 700;
    cursor: pointer;
  }}
</style>
</head>
<body>
<div class="container">
  <header>
    <div>
      <h1>{site_name}</h1>
      <div class="subtitle">
        Site ID: <code>{site_id}</code> &bull;
        Data: {qc_summary.get('date_start')} to {qc_summary.get('date_end')}
        ({qc_summary.get('complete_days', 0):,} complete days) &bull;
        Generated: {generated_utc}
      </div>
    </div>
    <div>
      <span class="badge {badge_cls}">Weather Backtest: {bt_status}</span>
    </div>
  </header>

  {alerts_html}

  <div class="kpi-grid">
    <div class="kpi-card">
      <div class="kpi-label">Target Design ({target_pct:.1f}% Uptime)</div>
      <div class="kpi-value">{target_headline}</div>
      <div class="kpi-sub">{target_sub}</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">Solar Resource</div>
      <div class="kpi-value">{_fmt_num(qc_summary.get('mean_sp_kwh_m2_day'), 4)} kWh/m&sup2;/day</div>
      <div class="kpi-sub">Complete years: {len(qc_summary.get('complete_years', []))} | Partial: {qc_summary.get('partial_years', [])}</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">Pareto Frontier</div>
      <div class="kpi-value">{len(pareto_designs)} optimal / {len(feasible_designs)} feasible</div>
      <div class="kpi-sub">{html.escape(x_spec.label)} vs. {html.escape(y_spec.label)}</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">Daily Site Load</div>
      <div class="kpi-value">{_fmt_num(config_dict['demand']['daily_load_wh'], 0)} Wh/day</div>
      <div class="kpi-sub">Schedule: <code>{html.escape(config_dict['demand']['load_schedule'])}</code> | Roof limit: {active_filters.get('max_roof_area_m2') or 'None'} m&sup2;</div>
    </div>
  </div>

  <div class="tabs" role="tablist">
    <button class="tab-btn active" data-tab="tab-overview">Overview &amp; Milestones</button>
    <button class="tab-btn" data-tab="tab-climate">Weather Check</button>
    <button class="tab-btn" data-tab="tab-pareto">Trade-Off Curve</button>
    <button class="tab-btn" data-tab="tab-battery">Worst-Year Battery</button>
    <button class="tab-btn" data-tab="tab-explorer">Design Explorer ({len(feasible_designs)})</button>
  </div>

  <section id="tab-overview" class="tab-panel active">
    <div class="card">
      <h2>Recommended Milestone Designs</h2>
      <p class="subtitle">Click any row to inspect full metrics. Ranges span system efficiency <code>[{e_low:.2f} .. {e_high:.2f}]</code> at midpoint <code>e={e_mid:.2f}</code>.</p>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Milestone</th>
              <th>CAPEX</th>
              <th>PV Capacity</th>
              <th>Roof Area</th>
              <th>Battery</th>
              <th>Uptime (mid)</th>
              <th>Uptime Range</th>
              <th>Worst Year</th>
              <th>Payback</th>
            </tr>
          </thead>
          <tbody>
            {''.join(milestone_rows_html)}
          </tbody>
        </table>
      </div>
      <div id="milestone-inspector" class="inspector"></div>
    </div>

    <div class="card">
      <h2>Weather Validation Summary</h2>
      <p>{html.escape(str(backtest.get('message', '')))}</p>
      <details>
        <summary>Data Quality Counts &amp; Stage Latencies</summary>
        <p class="subtitle">
          Raw rows: {qc_summary.get('raw_rows', 0):,} &bull;
          Missing/invalid rows: {qc_summary.get('missing_rows', 0):,} &bull;
          Duplicate rows: {qc_summary.get('duplicate_rows', 0):,} &bull;
          Dropped incomplete days: {qc_summary.get('dropped_incomplete_days', 0):,} &bull;
          Retained hours: {qc_summary.get('retained_hours', 0):,}
        </p>
        <ul>{timing_items}</ul>
      </details>
      <details>
        <summary>Hourly Demand Schedule &amp; Instant Re-Plot Command</summary>
        <div class="table-wrap" style="max-width:420px;margin-top:8px;">
          <table>
            <thead><tr><th>Hour</th><th>Share</th><th>Energy</th></tr></thead>
            <tbody>{weights_cells}</tbody>
          </table>
        </div>
        <p style="margin-top:10px;">Re-plot without re-simulating:<br><code>{html.escape(replot_cmd)}</code></p>
      </details>
    </div>
  </section>

  <section id="tab-climate" class="tab-panel">
    <div class="card">
      <h2>Stage 1 — Weather Stability &amp; Holdout Backtest</h2>
      <p>{html.escape(str(backtest.get('message', '')))}</p>
      {climate_chart_html}
    </div>
  </section>

  <section id="tab-pareto" class="tab-panel">
    <div class="card">
      <h2>Stage 3 — Pareto Trade-Off Curve ({html.escape(x_spec.label)} vs. {html.escape(y_spec.label)})</h2>
      {pareto_chart_html}
      <h3 style="margin-top:18px;font-size:1rem;">Pareto-Optimal Designs (Click column header to sort, click row to inspect)</h3>
      <div class="table-wrap">
        <table class="sortable-table">
          <thead>
            <tr>
              <th data-type="num">PV (Wp)</th>
              <th data-type="num">Battery (Wh)</th>
              <th data-type="num">Battery (Ah)</th>
              <th data-type="num">Roof (m&sup2;)</th>
              <th data-type="num">CAPEX</th>
              <th data-type="num">Uptime (%)</th>
              <th data-type="str">Eff. Range (%)</th>
              <th data-type="num">Worst Year (%)</th>
              <th data-type="num">Solar Offset (%)</th>
              <th data-type="num">Grid Fallback (kWh/yr)</th>
              <th data-type="num">Payback (yr)</th>
            </tr>
          </thead>
          <tbody>
            {''.join(pareto_rows_html)}
          </tbody>
        </table>
      </div>
      <div id="pareto-inspector" class="inspector"></div>
    </div>
  </section>

  <section id="tab-battery" class="tab-panel">
    <div class="card">
      <h2>Cloudiest-Year Hourly Battery Trace (Target Design)</h2>
      {battery_chart_html}
    </div>
  </section>

  <section id="tab-explorer" class="tab-panel">
    <div class="card">
      <h2>Interactive Design Explorer</h2>
      <div class="controls">
        <label>Filter PV/Battery: <input type="text" id="explorer-search" placeholder="e.g. 1200" /></label>
        <label><input type="checkbox" id="explorer-pareto-only" /> Pareto-only</label>
        <label>Min Uptime (%): <input type="number" id="explorer-min-uptime" step="0.5" min="0" max="100" value="0" style="width:85px;" /></label>
        <span id="explorer-count" class="subtitle"></span>
      </div>
      <div class="table-wrap">
        <table id="explorer-table">
          <thead>
            <tr>
              <th>Pareto</th>
              <th>PV (Wp)</th>
              <th>Battery (Wh)</th>
              <th>Roof (m&sup2;)</th>
              <th>CAPEX</th>
              <th>Uptime (%)</th>
              <th>Worst Year (%)</th>
              <th>Offset (%)</th>
              <th>Curtailment (%)</th>
              <th>Fallback (kWh/yr)</th>
              <th>Payback (yr)</th>
            </tr>
          </thead>
          <tbody id="explorer-tbody"></tbody>
        </table>
      </div>
      <div id="explorer-inspector" class="inspector"></div>
    </div>
  </section>
</div>

<div id="img-modal" class="modal" role="dialog" aria-label="Enlarged Chart">
  <button id="img-modal-close" class="modal-close" aria-label="Close chart">&times;</button>
  <img id="img-modal-target" src="" alt="Zoomed Chart" />
</div>

<script id="solar-pipeline-data" type="application/json">{embedded_json_str}</script>
<script>
(function() {{
  const payload = JSON.parse(document.getElementById("solar-pipeline-data").textContent);
  const paretoSet = new Set({pareto_keys_json});
  const filters = payload.active_filters || {{}};
  const feasibleRows = payload.grid_results.filter(r => {{
    if (filters.max_roof_area_m2 !== null && filters.max_roof_area_m2 !== undefined && r.roof_area_m2 > filters.max_roof_area_m2 + 1e-9) return false;
    if (filters.max_capex !== null && filters.max_capex !== undefined && r.capex > filters.max_capex + 1e-9) return false;
    if (filters.min_uptime !== null && filters.min_uptime !== undefined && r.uptime_pct < filters.min_uptime - 1e-9) return false;
    return true;
  }});

  // Tab switching
  const tabBtns = document.querySelectorAll(".tab-btn");
  const panels = document.querySelectorAll(".tab-panel");
  tabBtns.forEach(btn => {{
    btn.addEventListener("click", () => {{
      tabBtns.forEach(b => b.classList.remove("active"));
      panels.forEach(p => p.classList.remove("active"));
      btn.classList.add("active");
      document.getElementById(btn.dataset.tab).classList.add("active");
    }});
  }});

  // Click-to-zoom modal with Escape support
  const modal = document.getElementById("img-modal");
  const modalImg = document.getElementById("img-modal-target");
  document.querySelectorAll(".zoomable-chart").forEach(img => {{
    img.addEventListener("click", () => {{
      modalImg.src = img.src;
      modal.classList.add("open");
    }});
  }});
  modal.addEventListener("click", () => modal.classList.remove("open"));
  document.addEventListener("keydown", evt => {{
    if (evt.key === "Escape") modal.classList.remove("open");
  }});

  function findDesign(pv, bat) {{
    return payload.grid_results.find(r => r.pv_wp === Number(pv) && r.battery_wh === Number(bat));
  }}
  function renderInspector(containerId, design) {{
    const el = document.getElementById(containerId);
    if (!el || !design) return;
    el.innerHTML = `
      <strong>Selected Design: ${{design.pv_wp.toLocaleString()}} Wp PV + ${{design.battery_wh.toLocaleString()}} Wh Battery (${{design.battery_ah}} Ah)</strong>
      <div class="inspector-grid">
        <div><span class="kpi-label">CAPEX</span><br>${{Number(design.capex).toLocaleString()}}</div>
        <div><span class="kpi-label">Roof Area</span><br>${{design.roof_area_m2}} m&sup2;</div>
        <div><span class="kpi-label">Uptime (mid)</span><br>${{design.uptime_pct.toFixed(2)}}%</div>
        <div><span class="kpi-label">Eff. Range</span><br>[${{design.uptime_low_e_pct.toFixed(2)}} .. ${{design.uptime_high_e_pct.toFixed(2)}}]%</div>
        <div><span class="kpi-label">Worst / Best Year</span><br>${{design.worst_year_uptime_pct.toFixed(2)}}% (${{design.worst_year || "N/A"}}) / ${{design.best_year_uptime_pct.toFixed(2)}}%</div>
        <div><span class="kpi-label">Curtailment</span><br>${{design.curtailment_pct.toFixed(2)}}%</div>
        <div><span class="kpi-label">Grid Fallback</span><br>${{design.grid_fallback_kwh_year.toFixed(1)}} kWh/yr</div>
        <div><span class="kpi-label">Payback</span><br>${{design.payback_years !== null ? design.payback_years.toFixed(2) + " yr" : "N/A"}}</div>
      </div>`;
    el.classList.add("visible");
  }}

  document.querySelectorAll(".clickable-row").forEach(tr => {{
    tr.addEventListener("click", () => {{
      const tbody = tr.parentElement;
      tbody.querySelectorAll("tr").forEach(r => r.classList.remove("selected-row"));
      tr.classList.add("selected-row");
      const targetId = tr.closest("#tab-overview") ? "milestone-inspector" : "pareto-inspector";
      renderInspector(targetId, findDesign(tr.dataset.pv, tr.dataset.bat));
    }});
  }});

  // Sortable Pareto table (treat N/A as +Infinity so missing paybacks sort cleanly)
  document.querySelectorAll(".sortable-table th").forEach((th, colIdx) => {{
    let asc = true;
    th.addEventListener("click", () => {{
      const tbody = th.closest("table").querySelector("tbody");
      const rows = Array.from(tbody.querySelectorAll("tr")).filter(r => r.dataset.pv);
      const isNum = th.dataset.type === "num";
      rows.sort((a, b) => {{
        const va = a.children[colIdx].textContent.replace(/[,%]/g, "").trim();
        const vb = b.children[colIdx].textContent.replace(/[,%]/g, "").trim();
        if (isNum) {{
          const na = Number.isFinite(parseFloat(va)) ? parseFloat(va) : Number.POSITIVE_INFINITY;
          const nb = Number.isFinite(parseFloat(vb)) ? parseFloat(vb) : Number.POSITIVE_INFINITY;
          return asc ? na - nb : nb - na;
        }}
        return asc ? va.localeCompare(vb) : vb.localeCompare(va);
      }});
      asc = !asc;
      rows.forEach(r => tbody.appendChild(r));
    }});
  }});

  const expBody = document.getElementById("explorer-tbody");
  const expCount = document.getElementById("explorer-count");
  const searchInput = document.getElementById("explorer-search");
  const paretoChk = document.getElementById("explorer-pareto-only");
  const minUpInput = document.getElementById("explorer-min-uptime");

  function refreshExplorer() {{
    const q = searchInput.value.trim().toLowerCase();
    const onlyPareto = paretoChk.checked;
    const minU = parseFloat(minUpInput.value) || 0;
    const filtered = feasibleRows.filter(r => {{
      if (r.uptime_pct < minU) return false;
      const key = `${{r.pv_wp}}:${{r.battery_wh}}`;
      if (onlyPareto && !paretoSet.has(key)) return false;
      if (q && !(`${{r.pv_wp}} ${{r.battery_wh}}`).includes(q)) return false;
      return true;
    }});
    expCount.textContent = `Showing ${{filtered.length}} of ${{feasibleRows.length}} feasible designs`;
    expBody.innerHTML = filtered.map(r => {{
      const isP = paretoSet.has(`${{r.pv_wp}}:${{r.battery_wh}}`);
      return `<tr class="clickable-row" data-pv="${{r.pv_wp}}" data-bat="${{r.battery_wh}}">
        <td>${{isP ? "★" : ""}}</td>
        <td>${{r.pv_wp.toLocaleString()}}</td>
        <td>${{r.battery_wh.toLocaleString()}}</td>
        <td>${{r.roof_area_m2.toFixed(2)}}</td>
        <td>${{Number(r.capex).toLocaleString()}}</td>
        <td><strong>${{r.uptime_pct.toFixed(2)}}%</strong></td>
        <td>${{r.worst_year_uptime_pct.toFixed(2)}}%</td>
        <td>${{r.solar_offset_pct.toFixed(2)}}%</td>
        <td>${{r.curtailment_pct.toFixed(2)}}%</td>
        <td>${{r.grid_fallback_kwh_year.toFixed(1)}}</td>
        <td>${{r.payback_years !== null ? r.payback_years.toFixed(2) : "N/A"}}</td>
      </tr>`;
    }}).join("");

    expBody.querySelectorAll("tr.clickable-row").forEach(tr => {{
      tr.addEventListener("click", () => {{
        expBody.querySelectorAll("tr").forEach(r => r.classList.remove("selected-row"));
        tr.classList.add("selected-row");
        renderInspector("explorer-inspector", findDesign(tr.dataset.pv, tr.dataset.bat));
      }});
    }});
  }}

  searchInput.addEventListener("input", refreshExplorer);
  paretoChk.addEventListener("change", refreshExplorer);
  minUpInput.addEventListener("input", refreshExplorer);
  refreshExplorer();
}})();
</script>
</body>
</html>
"""
    return atomic_write_text(output_path, html_doc)
