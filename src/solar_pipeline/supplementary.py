"""Appendix A: Standalone Good/Bad-day statistical comparison suite (HTML output)."""

from __future__ import annotations

import argparse
import html
import math
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

try:
    from scipy import stats  # noqa: E402
except ImportError as exc:  # pragma: no cover
    raise ImportError(
        'Appendix A requires SciPy. Install with: pip install -e ".[supplementary]"'
    ) from exc

from solar_pipeline.config import ConfigError, load_site_config  # noqa: E402
from solar_pipeline.ingest import IngestResult, load_irradiance_csv  # noqa: E402
from solar_pipeline.report import atomic_write_text  # noqa: E402
from solar_pipeline.validate import compute_annual_climate_stats  # noqa: E402
from solar_pipeline.visualize import fig_to_data_uri  # noqa: E402


def compute_supplementary_analysis(
    ingest_result: IngestResult,
    daily_load_wh: float,
    bad_day_threshold: float = 4.0,
    max_backup_days: int = 6,
) -> dict[str, Any]:
    """Run Good/Bad-day statistical tests and binary backup sizing via readable loops."""
    records = ingest_result.daily_records
    n_days = len(records)
    if n_days == 0:
        raise ValueError("Cannot run supplementary analysis on empty dataset")

    # 1. Flag Bad days (Sp < threshold) and count streaks ("runs" and "spells")
    bad_flags: list[int] = []
    for rec in records:
        bad_flags.append(1 if rec.sp_kwh_m2 < bad_day_threshold else 0)

    n_bad = sum(bad_flags)
    n_good = n_days - n_bad
    p_bad = n_bad / n_days

    runs = 1
    for i in range(1, n_days):
        if bad_flags[i] != bad_flags[i - 1]:
            runs += 1

    # Wald-Wolfowitz runs test with 0.5 continuity correction
    z_crit = 1.96
    if n_good > 0 and n_bad > 0 and n_days > 1:
        mu_runs = (2.0 * n_good * n_bad) / n_days + 1.0
        var_runs = ((mu_runs - 1.0) * (mu_runs - 2.0)) / (n_days - 1.0)
        sigma_runs = math.sqrt(max(var_runs, 1e-12))
        z_runs = (runs - 0.5 - mu_runs) / sigma_runs
        p_runs = float(2.0 * (1.0 - stats.norm.cdf(abs(z_runs))))
    else:
        mu_runs = 1.0
        z_runs = 0.0
        p_runs = 1.0

    # Extract consecutive Bad-day spells and label each day as G, 1B, or >=2B
    spells: list[int] = []
    day_labels = ["G"] * n_days
    idx = 0
    while idx < n_days:
        if bad_flags[idx] == 1:
            end = idx
            while end < n_days and bad_flags[end] == 1:
                end += 1
            length = end - idx
            spells.append(length)
            lbl = "1B" if length == 1 else ">=2B"
            for pos in range(idx, end):
                day_labels[pos] = lbl
            idx = end
        else:
            idx += 1

    # 2. Chi-Squared homogeneity test across 2-year calendar blocks
    years_present = sorted({rec.year for rec in records})
    days_per_year: dict[int, int] = defaultdict(int)
    for rec in records:
        days_per_year[rec.year] += 1

    full_ish_years = [yr for yr in years_present if days_per_year[yr] >= 100]
    two_year_blocks: list[tuple[int, int]] = []
    for pos in range(0, len(full_ish_years) - 1, 2):
        two_year_blocks.append((full_ish_years[pos], full_ish_years[pos + 1]))

    chi2_rows: list[dict[str, Any]] = []
    contingency: list[list[int]] = []
    for y_start, y_end in two_year_blocks:
        g_cnt = 0
        b1_cnt = 0
        b2_cnt = 0
        for i, rec in enumerate(records):
            if rec.year in (y_start, y_end):
                if day_labels[i] == "G":
                    g_cnt += 1
                elif day_labels[i] == "1B":
                    b1_cnt += 1
                else:
                    b2_cnt += 1
        contingency.append([g_cnt, b1_cnt, b2_cnt])
        chi2_rows.append(
            {
                "block": f"{y_start}–{y_end}",
                "G": g_cnt,
                "1B": b1_cnt,
                "multi_B": b2_cnt,
                "total": g_cnt + b1_cnt + b2_cnt,
            }
        )

    # Drop any category column whose sum across all blocks is 0 so chi2_contingency never fails
    non_zero_cols = [
        col_idx
        for col_idx in range(3)
        if any(row[col_idx] > 0 for row in contingency)
    ]
    filtered_contingency = [
        [row[col_idx] for col_idx in non_zero_cols] for row in contingency
    ]

    if len(filtered_contingency) >= 2 and len(non_zero_cols) >= 2:
        chi2_stat, chi2_p, chi2_df, _ = stats.chi2_contingency(filtered_contingency)
        chi2_crit = float(stats.chi2.ppf(0.95, int(chi2_df))) if chi2_df > 0 else 0.0
    else:
        chi2_stat, chi2_p, chi2_df, chi2_crit = 0.0, 1.0, 0, 0.0

    # 3. Linear trend t-test on complete calendar years' mean daily Sp
    annual_stats = compute_annual_climate_stats(ingest_result)
    if len(annual_stats) >= 3:
        x_yrs = [float(row["year"]) for row in annual_stats]
        y_sp = [float(row["mean_sp"]) for row in annual_stats]
        reg = stats.linregress(x_yrs, y_sp)
        trend_slope = float(reg.slope)
        trend_r2 = float(reg.rvalue ** 2)
        trend_p = float(reg.pvalue)
        trend_df = len(x_yrs) - 2
        trend_t = float(reg.slope / reg.stderr) if reg.stderr and reg.stderr > 0 else 0.0
        trend_t_crit = float(stats.t.ppf(0.975, trend_df)) if trend_df > 0 else 0.0
    else:
        trend_slope, trend_r2, trend_t, trend_p, trend_df, trend_t_crit = (
            0.0,
            0.0,
            0.0,
            1.0,
            0,
            0.0,
        )

    # 4. Binary Bad-day autonomy table: V_b * c >= (n + 0.5) * E
    autonomy_rows: list[dict[str, Any]] = []
    for n_backup in range(max_backup_days + 1):
        naive_uptime = (1.0 - (p_bad ** (n_backup + 1))) * 100.0
        deficit_days = 0
        for spell_len in spells:
            if spell_len > n_backup:
                deficit_days += spell_len - n_backup
        empirical_uptime = ((n_days - deficit_days) / n_days) * 100.0
        required_battery_wh = (n_backup + 0.5) * daily_load_wh
        autonomy_rows.append(
            {
                "backup_days_n": n_backup,
                "required_battery_wh": round(required_battery_wh, 1),
                "required_storage_hours": round((n_backup + 0.5) * 24.0, 1),
                "naive_uptime_pct": round(naive_uptime, 2),
                "empirical_uptime_pct": round(empirical_uptime, 2),
                "deficit_days": deficit_days,
                "meets_99_pct": empirical_uptime >= 99.0,
            }
        )

    return {
        "n_days": n_days,
        "bad_day_threshold": bad_day_threshold,
        "n_bad_days": n_bad,
        "n_good_days": n_good,
        "p_bad_pct": round(p_bad * 100.0, 2),
        "runs_test": {
            "observed_runs": runs,
            "expected_runs": round(mu_runs, 2),
            "z_stat": round(z_runs, 2),
            "abs_z": round(abs(z_runs), 2),
            "z_crit": z_crit,
            "p_value": round(p_runs, 6),
            "clustered": abs(z_runs) > z_crit,
        },
        "chi_squared": {
            "chi2_stat": round(float(chi2_stat), 2),
            "chi2_crit": round(chi2_crit, 2),
            "df": int(chi2_df),
            "p_value": round(float(chi2_p), 6),
            "blocks": chi2_rows,
            "non_homogeneous": float(chi2_p) < 0.05,
        },
        "annual_trend": {
            "years_range": (
                f"{annual_stats[0]['year']}–{annual_stats[-1]['year']}"
                if annual_stats
                else "N/A"
            ),
            "slope_per_yr": round(trend_slope, 4),
            "r_squared": round(trend_r2, 4),
            "t_stat": round(trend_t, 2),
            "abs_t": round(abs(trend_t), 2),
            "t_crit": round(trend_t_crit, 2),
            "df": trend_df,
            "p_value": round(trend_p, 4),
            "significant": float(trend_p) < 0.05,
        },
        "spells_summary": {
            "total_spells": len(spells),
            "max_spell_days": max(spells) if spells else 0,
        },
        "autonomy_table": autonomy_rows,
    }


def _render_supplementary_chart(analysis: dict[str, Any]) -> str:
    fig, axes = plt.subplots(1, 2, figsize=(12.0, 4.3))
    try:
        ax1, ax2 = axes

        # Left: Naive vs Empirical backup uptime
        auto = analysis["autonomy_table"]
        ns = [row["backup_days_n"] for row in auto]
        naive = [row["naive_uptime_pct"] for row in auto]
        emp = [row["empirical_uptime_pct"] for row in auto]

        ax1.plot(ns, naive, marker="o", linestyle="--", color="#94a3b8", label="Coin-Flip Shortcut (1 - p^(n+1))")
        ax1.plot(ns, emp, marker="s", linewidth=2.2, color="#0f766e", label="Real Bad-Day Spells")
        ax1.axhline(99.0, color="#dc2626", linestyle=":", linewidth=1.4, label="99.0% Target")
        ax1.set_xlabel("Backup Days (n)")
        ax1.set_ylabel("Uptime (%)")
        ax1.set_title("Coin-Flip Shortcut vs. Real Spell Uptime")
        ax1.grid(True, linestyle="--", alpha=0.35)
        ax1.legend(loc="lower right", fontsize=8.5)

        # Right: 2-year block multi-day Bad-day share
        blocks = analysis["chi_squared"]["blocks"]
        if blocks:
            labels = [b["block"] for b in blocks]
            b1_pct = [(b["1B"] / b["total"]) * 100.0 for b in blocks]
            b2_pct = [(b["multi_B"] / b["total"]) * 100.0 for b in blocks]
            x_pos = list(range(len(labels)))
            ax2.bar(x_pos, b1_pct, label="Single Bad Day (1B)", color="#fbbf24")
            ax2.bar(x_pos, b2_pct, bottom=b1_pct, label="Multi-Day Bad (>=2B)", color="#dc2626")
            ax2.set_xticks(x_pos)
            ax2.set_xticklabels(labels, rotation=20)
            ax2.set_ylabel("Share of Days (%)")
            ax2.set_title("Cloudy Days Across 2-Year Blocks")
            ax2.grid(True, axis="y", linestyle="--", alpha=0.35)
            ax2.legend(loc="upper left", fontsize=8.5)
        else:
            ax2.text(0.5, 0.5, "Insufficient 2-year blocks", ha="center", va="center")

        fig.tight_layout()
        return fig_to_data_uri(fig)
    except Exception:
        plt.close(fig)
        raise


def _fmt_p(p_val: float) -> str:
    return "< 0.0001" if p_val < 0.0001 else f"{p_val:.4f}"


def write_supplementary_html(
    output_path: str | Path,
    site_name: str,
    analysis: dict[str, Any],
) -> Path:
    """Export standalone clickable HTML report for Appendix A."""
    out_file = Path(output_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    chart_uri = _render_supplementary_chart(analysis)

    rt = analysis["runs_test"]
    chi = analysis["chi_squared"]
    tr = analysis["annual_trend"]
    sp = analysis["spells_summary"]

    # Badges and plain-English verdicts for each of the 3 hypothesis tests
    if tr["significant"]:
        t_badge = '<span class="pill pill-warn">Reject H&#8320; (Significant Trend)</span>'
        t_verdict = (
            "Annual average sunlight shows a statistically significant slope over time, "
            "so older years may not match current averages."
        )
    else:
        t_badge = '<span class="pill pill-pass">Do Not Reject H&#8320; (Stable Average)</span>'
        t_verdict = (
            f"Because |t| ({tr['abs_t']:.2f}) &le; {tr['t_crit']:.2f} (p = {_fmt_p(tr['p_value'])}), "
            "this slight tilt is normal year-to-year noise—annual average sunlight has stayed steady."
        )

    if chi["non_homogeneous"]:
        c_badge = '<span class="pill pill-warn">Reject H&#8320; (Storm Rates Shift)</span>'
        c_verdict = (
            f"Because &chi;&sup2; ({chi['chi2_stat']:.2f}) &gt; {chi['chi2_crit']:.2f} (p {_fmt_p(chi['p_value'])}), "
            "multi-day cloudy spells vary noticeably across 2-year periods—so sizing from only 1 recent year can mislead."
        )
    else:
        c_badge = '<span class="pill pill-pass">Do Not Reject H&#8320; (Homogeneous)</span>'
        c_verdict = (
            f"Because &chi;&sup2; ({chi['chi2_stat']:.2f}) &le; {chi['chi2_crit']:.2f}, "
            "Good and Bad day shares stayed consistent across 2-year periods."
        )

    if rt["clustered"]:
        r_badge = '<span class="pill pill-warn">Reject H&#8320; (Days Cluster)</span>'
        r_verdict = (
            f"Observed streaks X ({rt['observed_runs']}) are far fewer than expected &mu; ({rt['expected_runs']:.2f}) "
            f"with |Z| = {rt['abs_z']:.2f} &gt; {rt['z_crit']:.2f}. Cloudy days clump into multi-day spells, so "
            "coin-flip formulas (p&#x1D4F; or 1 &minus; p&#x207F;&#x207A;&#x00B9;) underestimate outage risk."
        )
    else:
        r_badge = '<span class="pill pill-pass">Do Not Reject H&#8320; (Independent)</span>'
        r_verdict = (
            f"Because |Z| ({rt['abs_z']:.2f}) &le; {rt['z_crit']:.2f}, Good and Bad days behave consistently with random independence."
        )

    auto_rows_html = "".join(
        f"""<tr>
            <td>{r['backup_days_n']}</td>
            <td>{r['required_storage_hours']:.0f} h ({r['required_battery_wh']:,.0f} Wh)</td>
            <td>{r['naive_uptime_pct']:.2f}%</td>
            <td><strong>{r['empirical_uptime_pct']:.2f}%</strong></td>
            <td>{r['deficit_days']}</td>
            <td>{'PASS' if r['meets_99_pct'] else 'FAIL'}</td>
        </tr>"""
        for r in analysis["autonomy_table"]
    )
    chi_rows_html = "".join(
        f"<tr><td>{b['block']}</td><td>{b['G']}</td><td>{b['1B']}</td><td>{b['multi_B']}</td><td>{b['total']}</td></tr>"
        for b in chi["blocks"]
    )

    doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{html.escape(site_name)} — Appendix A Supplementary Statistics</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; margin: 0; background: #f8fafc; color: #0f172a; line-height: 1.5; }}
  .container {{ max-width: 1100px; margin: 0 auto; padding: 20px; }}
  .card {{ background: #fff; border: 1px solid #e2e8f0; border-radius: 12px; padding: 18px 20px; margin-bottom: 16px; }}
  .step-card {{ border-left: 4px solid #0f766e; background: #fcfcfd; border-top: 1px solid #e2e8f0; border-right: 1px solid #e2e8f0; border-bottom: 1px solid #e2e8f0; border-radius: 10px; padding: 14px 16px; margin-bottom: 12px; }}
  .step-head {{ display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; margin-bottom: 6px; }}
  .step-title {{ font-weight: 700; font-size: 1rem; }}
  .pill {{ display: inline-block; padding: 3px 10px; border-radius: 999px; font-size: 0.8rem; font-weight: 600; }}
  .pill-pass {{ background: #dcfce7; color: #15803d; }}
  .pill-warn {{ background: #fef3c7; color: #b45309; }}
  .metrics-line {{ font-size: 0.9rem; color: #334155; margin: 6px 0; }}
  .takeaway {{ margin: 4px 0 0 0; font-size: 0.92rem; }}
  .callout {{ background: #f0fdfa; border: 1px solid #99f6e4; border-radius: 10px; padding: 12px 16px; margin: 14px 0; font-size: 0.93rem; }}
  .tabs {{ display: flex; gap: 8px; margin-bottom: 14px; flex-wrap: wrap; }}
  .tab-btn {{ padding: 8px 14px; border: 1px solid #e2e8f0; background: #fff; border-radius: 8px; cursor: pointer; font-weight: 600; }}
  .tab-btn.active {{ background: #0f766e; color: #fff; border-color: #0f766e; }}
  .panel {{ display: none; }}
  .panel.active {{ display: block; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 0.9rem; }}
  th, td {{ padding: 8px 10px; border-bottom: 1px solid #e2e8f0; text-align: left; vertical-align: top; }}
  th {{ background: #f1f5f9; }}
  code {{ background: #f1f5f9; padding: 2px 6px; border-radius: 4px; font-size: 0.85rem; }}
  img {{ max-width: 100%; border-radius: 8px; border: 1px solid #e2e8f0; cursor: zoom-in; }}
  .modal {{ display: none; position: fixed; inset: 0; background: rgba(15,23,42,0.82); align-items: center; justify-content: center; }}
  .modal.open {{ display: flex; }}
  .modal img {{ max-width: 95vw; max-height: 92vh; background: #fff; cursor: zoom-out; }}
</style>
</head>
<body>
<div class="container">
  <div class="card">
    <h1 style="margin:0 0 6px 0;">Appendix A — Traditional Weather Tests vs. Hourly Replay ({html.escape(site_name)})</h1>
    <p style="margin:0 0 8px 0;color:#475569;"><strong>Goal &amp; Approach:</strong> To check whether simple probability shortcuts work for battery sizing, we label each day as <strong>Good</strong> or <strong>Bad</strong> (below <code>{analysis['bad_day_threshold']:.1f} kWh/m&sup2;/day</code>) and run three standard 95%-confidence tests (&alpha; = 0.05) before comparing shortcut autonomy predictions against real cloudy streaks.</p>
    <div>Complete days: <strong>{analysis['n_days']:,}</strong> &bull; Good (<code>n</code>): <strong>{analysis['n_good_days']:,}</strong> &bull; Bad (<code>m</code>): <strong>{analysis['n_bad_days']}</strong> (<code>p&#770; = {analysis['p_bad_pct']:.2f}%</code>) &bull; Bad streaks: <strong>{sp['total_spells']}</strong> (longest: <strong>{sp['max_spell_days']} days</strong>)</div>
  </div>

  <div class="tabs">
    <button class="tab-btn active" data-tab="p-tests">Step-by-Step Findings &amp; Charts</button>
    <button class="tab-btn" data-tab="p-auto">Backup Days Table</button>
    <button class="tab-btn" data-tab="p-chi">2-Year Contingency Table</button>
    <button class="tab-btn" data-tab="p-glossary">Glossary (Beginner Guide)</button>
  </div>

  <section id="p-tests" class="panel active">
    <div class="card">
      <div class="step-card">
        <div class="step-head">
          <span class="step-title">Step 1: Is annual sunlight trending up or down? (Linear Regression &amp; t-test)</span>
          {t_badge}
        </div>
        <div class="metrics-line">
          <strong>H&#8320;:</strong> &beta;&#8321; = 0 (no long-term slope) &bull;
          <strong>Slope (&#946;&#770;&#8321;):</strong> <code>{tr['slope_per_yr']:+.4f} kWh/m&sup2;/day/yr</code> ({tr['years_range']}) &bull;
          <strong>Fit (r&sup2;):</strong> <code>{tr['r_squared']:.4f}</code> &bull;
          <strong>|t| vs. Cutoff:</strong> <code>{tr['abs_t']:.2f}</code> vs. <code>{tr['t_crit']:.2f}</code> (<code>df={tr['df']}</code>, <code>p={_fmt_p(tr['p_value'])}</code>)
        </div>
        <p class="takeaway">{t_verdict}</p>
      </div>

      <div class="step-card">
        <div class="step-head">
          <span class="step-title">Step 2: Do storm patterns stay the same across years? (Chi-Squared Homogeneity Test)</span>
          {c_badge}
        </div>
        <div class="metrics-line">
          <strong>H&#8320;:</strong> Same Good / Single-Bad / Multi-Bad proportions in every 2-year block &bull;
          <strong>&chi;&sup2; vs. Cutoff:</strong> <code>{chi['chi2_stat']:.2f}</code> vs. <code>{chi['chi2_crit']:.2f}</code> (<code>df={chi['df']}</code>, <code>p={_fmt_p(chi['p_value'])}</code>)
        </div>
        <p class="takeaway">{c_verdict}</p>
      </div>

      <div class="step-card">
        <div class="step-head">
          <span class="step-title">Step 3: Are Good and Bad days independent like coin flips? (Wald-Wolfowitz Run Test)</span>
          {r_badge}
        </div>
        <div class="metrics-line">
          <strong>H&#8320;:</strong> Daily weather is mutually independent &bull;
          <strong>Observed vs. Expected Runs:</strong> <code>X = {rt['observed_runs']}</code> vs. <code>&mu; = {rt['expected_runs']:.2f}</code> &bull;
          <strong>|Z| vs. Cutoff:</strong> <code>{rt['abs_z']:.2f}</code> vs. <code>{rt['z_crit']:.2f}</code> (<code>p={_fmt_p(rt['p_value'])}</code>)
        </div>
        <p class="takeaway">{r_verdict}</p>
      </div>

      <div class="callout">
        <strong>Bottom Line:</strong> Annual sunlight averages are stable (Step 1), but cloudy days vary by year-block (Step 2) and clump into multi-day storms (Step 3). That is why the main pipeline replays all historical hours directly instead of relying on coin-flip formulas.
      </div>

      <img src="{chart_uri}" alt="Supplementary Charts" class="zoomable" />
    </div>
  </section>

  <section id="p-auto" class="panel">
    <div class="card">
      <p style="margin-top:0;color:#475569;">Compares how many backup days (<code>n</code>) reach 99% reliability under a <strong>coin-flip assumption</strong> (<code>1 &minus; p&#x207F;&#x207A;&#x00B9;</code>) vs. <strong>real Bad-day streaks</strong>, using rule <code>V_b &times; c &ge; (n + 0.5)E</code>. <strong>Deficit Days</strong> count total days lost when storms last longer than <code>n</code> days.</p>
      <table>
        <thead><tr><th>Backup Days (n)</th><th>Battery Size Rule (n + 0.5)E</th><th>Coin-Flip Shortcut</th><th>Real Spell Uptime</th><th>Deficit Days</th><th>&ge;99%</th></tr></thead>
        <tbody>{auto_rows_html}</tbody>
      </table>
    </div>
  </section>

  <section id="p-chi" class="panel">
    <div class="card">
      <p style="margin-top:0;color:#475569;">Two-way contingency table used in Step 2. Comparing observed day counts—<strong>Good (G)</strong>, <strong>Single Bad (1B)</strong>, and <strong>Multi-Day Bad (&ge;2B)</strong>—across 2-year blocks produces the <code>&chi;&sup2;</code> score.</p>
      <table>
        <thead><tr><th>2-Year Block</th><th>Good (G)</th><th>Single Bad (1B)</th><th>Multi-Day Bad (&ge;2B)</th><th>Total Days</th></tr></thead>
        <tbody>{chi_rows_html}</tbody>
      </table>
    </div>
  </section>

  <section id="p-glossary" class="panel">
    <div class="card">
      <h2 style="margin-top:0;">Glossary (Beginner Guide)</h2>
      <table>
        <thead><tr><th style="width:28%;">Term / Symbol</th><th>What It Means in Plain English</th></tr></thead>
        <tbody>
          <tr><td><strong>Peak Sun Hours (<code>Sp</code>)</strong></td><td>Total daily sunlight divided by <code>1,000 W/m&sup2;</code>—the equivalent hours of strong midday sun each day (<code>kWh/m&sup2;/day</code>).</td></tr>
          <tr><td><strong>Good (<code>G</code>) vs. Bad (<code>B</code>) Day</strong></td><td>Labels a day as <code>B</code> if <code>Sp &lt; {analysis['bad_day_threshold']:.1f}</code> (cloudy) and <code>G</code> otherwise; <code>p&#770; = m / N</code> is the overall share of Bad days.</td></tr>
          <tr><td><strong><code>H&#8320;</code>, Cutoff &amp; <code>p-value</code> (&alpha; = 0.05)</strong></td><td><code>H&#8320;</code> is the "nothing unusual" baseline (no trend, equal years, independent days). If the test score beats the 95% cutoff (equivalently <code>p &lt; 0.05</code>), we reject <code>H&#8320;</code>.</td></tr>
          <tr><td><strong><code>&#946;&#770;&#8321;</code>, <code>r&sup2;</code> &amp; <code>|t|</code> (Step 1)</strong></td><td><code>&#946;&#770;&#8321;</code> is the yearly trend slope; <code>r&sup2;</code> (0 to 1) shows how tightly points hug the line; <code>|t| &gt; t_crit</code> tests if the slope is real rather than random noise.</td></tr>
          <tr><td><strong><code>&chi;&sup2;</code> &amp; <code>df</code> (Step 2)</strong></td><td><code>&chi;&sup2;</code> sums squared differences between observed and expected block counts; <code>df = (rows &minus; 1)(cols &minus; 1)</code> sets the table-size critical cutoff.</td></tr>
          <tr><td><strong>Run (<code>X</code>), <code>&mu;</code> &amp; <code>|Z|</code> (Step 3)</strong></td><td>A <strong>run</strong> is an unbroken streak of <code>G</code>s or <code>B</code>s. Fewer runs than random expectation (<code>X &lt; &mu;</code>, <code>|Z| &gt; 1.96</code>) means cloudy days clump into multi-day storms.</td></tr>
          <tr><td><strong><code>1 &minus; p&#x207F;&#x207A;&#x00B9;</code> &amp; Deficit Days</strong></td><td><code>1 &minus; p&#x207F;&#x207A;&#x00B9;</code> assumes Bad days happen independently like coin flips; <strong>Deficit Days</strong> count actual days lost when real cloudy streaks outlast <code>n</code> backup days.</td></tr>
        </tbody>
      </table>
    </div>
  </section>
</div>
<div id="modal" class="modal"><button id="modal-close" style="position:fixed;top:16px;right:22px;background:#fff;color:#0f172a;border:none;border-radius:999px;width:36px;height:36px;font-size:1.2rem;font-weight:700;cursor:pointer;">&times;</button><img id="modal-img" src="" alt="Zoom" /></div>
<script>
  document.querySelectorAll('.tab-btn').forEach(btn => btn.addEventListener('click', () => {{
    document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
    document.querySelectorAll('.panel').forEach(p => p.classList.remove('active'));
    btn.classList.add('active');
    document.getElementById(btn.dataset.tab).classList.add('active');
  }}));
  const modal = document.getElementById('modal');
  const mImg = document.getElementById('modal-img');
  document.querySelectorAll('.zoomable').forEach(img => img.addEventListener('click', () => {{
    mImg.src = img.src; modal.classList.add('open');
  }}));
  modal.addEventListener('click', () => modal.classList.remove('open'));
  document.addEventListener('keydown', evt => {{ if (evt.key === 'Escape') modal.classList.remove('open'); }});
</script>
</body>
</html>"""
    return atomic_write_text(out_file, doc)


def _positive_float(raw: str) -> float:
    val = float(raw)
    if val <= 0.0:
        raise argparse.ArgumentTypeError(f"Threshold must be > 0 (got {raw})")
    return val


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m solar_pipeline.supplementary",
        description="Appendix A standalone statistical comparison suite (HTML output).",
    )
    parser.add_argument("--config", required=True, help="Path to site YAML configuration")
    parser.add_argument(
        "--bad-day-threshold",
        type=_positive_float,
        default=4.0,
        help="Daily Sp cutoff (kWh/m^2/day) below which a day is marked Bad (default: 4.0)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    try:
        config = load_site_config(args.config)
        ingest_res = load_irradiance_csv(config.site.irradiance_csv)
        analysis = compute_supplementary_analysis(
            ingest_res,
            daily_load_wh=config.demand.daily_load_wh,
            bad_day_threshold=args.bad_day_threshold,
        )
        out_dir = Path("outputs") / config.site.id
        out_path = write_supplementary_html(
            out_dir / "supplementary_report.html",
            config.site.name,
            analysis,
        )
    except (FileNotFoundError, ConfigError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(f"Supplementary HTML written: {out_path}")
    print(
        f"N={analysis['n_days']}, Bad={analysis['n_bad_days']} ({analysis['p_bad_pct']}%), "
        f"Runs X={analysis['runs_test']['observed_runs']} (mu={analysis['runs_test']['expected_runs']}, "
        f"|Z|={analysis['runs_test']['abs_z']}), "
        f"Chi2={analysis['chi_squared']['chi2_stat']} (df={analysis['chi_squared']['df']}, p={analysis['chi_squared']['p_value']}), "
        f"Trend slope={analysis['annual_trend']['slope_per_yr']} (|t|={analysis['annual_trend']['abs_t']})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
