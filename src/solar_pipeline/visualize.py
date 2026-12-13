"""In-memory Matplotlib chart generation encoded directly for HTML embedding."""

from __future__ import annotations

import base64
import io
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.ticker import FuncFormatter  # noqa: E402

from solar_pipeline.pareto import get_metric_spec  # noqa: E402


def fig_to_data_uri(fig: plt.Figure, dpi: int = 135) -> str:
    """Serialize a Matplotlib figure to an inline PNG data URI and always close it."""
    buf = io.BytesIO()
    try:
        fig.savefig(buf, format="png", dpi=dpi, bbox_inches="tight")
        encoded = base64.b64encode(buf.getvalue()).decode("ascii")
        return f"data:image/png;base64,{encoded}"
    finally:
        plt.close(fig)


def render_climate_and_backtest_chart(
    annual_stats: list[dict[str, Any]],
    backtest: dict[str, Any],
) -> str:
    """Plot annual mean Sp + worst 3-day sunlight and the holdout backtest verdict."""
    fig, axes = plt.subplots(1, 2, figsize=(12.5, 4.4))
    try:
        ax1, ax2 = axes

        if annual_stats:
            yrs = [row["year"] for row in annual_stats]
            mean_sp = [row["mean_sp"] for row in annual_stats]
            min_3d = [row["min_3day_sp"] for row in annual_stats]

            l1 = ax1.plot(
                yrs,
                mean_sp,
                marker="o",
                color="#0f766e",
                linewidth=2.2,
                label="Annual Mean Sp (kWh/m²/day)",
            )
            ax1.set_xlabel("Complete Calendar Year")
            ax1.set_ylabel("Mean Daily Sp (kWh/m²/day)", color="#0f766e")
            ax1.tick_params(axis="y", labelcolor="#0f766e")
            ax1.set_title("Annual Sunlight & Worst 3-Day Spell")
            ax1.grid(True, linestyle="--", alpha=0.35)

            ax1_r = ax1.twinx()
            l2 = ax1_r.plot(
                yrs,
                min_3d,
                marker="s",
                linestyle="--",
                color="#d97706",
                linewidth=1.8,
                label="Lowest 3-Day Sum (kWh/m²)",
            )
            ax1_r.set_ylabel("Lowest 3-Day Total (kWh/m²)", color="#d97706")
            ax1_r.tick_params(axis="y", labelcolor="#d97706")

            lines = l1 + l2
            labels = [ln.get_label() for ln in lines]
            ax1.legend(lines, labels, loc="lower left", fontsize=8.5, framealpha=0.9)
        else:
            ax1.text(0.5, 0.5, "No complete calendar years available", ha="center", va="center")
            ax1.set_title("Annual Sunlight & Worst 3-Day Spell")

        if backtest.get("status") != "skipped" and backtest.get("holdout_uptime_pct") is not None:
            train_yrs = backtest["train_years"]
            hold_yrs = backtest["holdout_years"]
            low_e = float(backtest["train_uptime_low_e_pct"])
            mid_e = float(backtest["train_uptime_mid_e_pct"])
            high_e = float(backtest["train_uptime_high_e_pct"])
            worst_yr = float(backtest["train_worst_year_uptime_pct"])
            bound = float(backtest["conservative_bound_pct"])
            hold_u = float(backtest["holdout_uptime_pct"])

            x_labels = [
                f"Train\n({train_yrs[0]}–{train_yrs[-1]})",
                f"Holdout\n({hold_yrs[0]}–{hold_yrs[-1]})",
            ]
            ax2.fill_between(
                [0 - 0.18, 0 + 0.18],
                [low_e, low_e],
                [high_e, high_e],
                color="#0ea5e9",
                alpha=0.28,
                label="Train [e_low .. e_high] Range",
            )
            ax2.scatter([0], [mid_e], color="#0284c7", s=80, zorder=5, label=f"Train Midpoint ({mid_e:.2f}%)")
            ax2.scatter([0], [worst_yr], color="#f59e0b", marker="v", s=85, zorder=5, label=f"Train Worst Year ({worst_yr:.2f}%)")
            ax2.axhline(bound, color="#dc2626", linestyle=":", linewidth=1.6, label=f"Conservative Bound ({bound:.2f}%)")

            hold_color = "#16a34a" if backtest.get("passed") else "#dc2626"
            ax2.scatter([1], [hold_u], color=hold_color, s=110, zorder=6, label=f"Actual Holdout ({hold_u:.2f}%)")

            ax2.set_xticks([0, 1])
            ax2.set_xticklabels(x_labels)
            ax2.set_xlim(-0.5, 1.5)
            y_min = max(0.0, min(low_e, worst_yr, hold_u) - 3.0)
            ax2.set_ylim(y_min, 100.6)
            ax2.set_ylabel("Uptime (%)")
            verdict_txt = "PASS" if backtest.get("passed") else "WEATHER-SHIFT WARNING"
            ax2.set_title(
                f"Past Predicts Recent Backtest ({verdict_txt})\n"
                f"Design: {backtest['chosen_pv_wp']} Wp / {backtest['chosen_battery_wh']} Wh"
            )
            ax2.grid(True, linestyle="--", alpha=0.35)
            ax2.legend(loc="lower left", fontsize=8.0, framealpha=0.9)
        else:
            ax2.text(
                0.5,
                0.5,
                backtest.get("message", "Backtest skipped"),
                ha="center",
                va="center",
                wrap=True,
            )
            ax2.set_title("Past Predicts Recent Backtest")

        fig.tight_layout()
        return fig_to_data_uri(fig)
    except Exception:
        plt.close(fig)
        raise


def render_pareto_chart(
    feasible: list[dict[str, Any]],
    pareto: list[dict[str, Any]],
    x_metric: str,
    y_metric: str,
    show_uncertainty_band: bool,
    target_uptime_pct: float,
    target_design: dict[str, Any] | None = None,
) -> str:
    """Plot feasible designs, Pareto frontier, efficiency band, worst-year curve, and target."""
    x_spec = get_metric_spec(x_metric)
    y_spec = get_metric_spec(y_metric)

    fig, ax = plt.subplots(figsize=(9.5, 5.2))
    try:
        feas_pts = [
            (float(r[x_metric]), float(r[y_metric]))
            for r in feasible
            if r.get(x_metric) is not None and r.get(y_metric) is not None
        ]
        if feas_pts:
            ax.scatter(
                [p[0] for p in feas_pts],
                [p[1] for p in feas_pts],
                color="#94a3b8",
                alpha=0.45,
                s=28,
                label=f"Feasible Designs ({len(feas_pts)})",
            )

        if pareto:
            px = [float(r[x_metric]) for r in pareto]
            py = [float(r[y_metric]) for r in pareto]

            if show_uncertainty_band and y_metric == "uptime_pct":
                y_low = [float(r["uptime_low_e_pct"]) for r in pareto]
                y_high = [float(r["uptime_high_e_pct"]) for r in pareto]
                y_worst = [float(r["worst_year_uptime_pct"]) for r in pareto]

                ax.fill_between(
                    px,
                    y_low,
                    y_high,
                    color="#0ea5e9",
                    alpha=0.22,
                    label="Efficiency Band [e_low .. e_high]",
                )
                ax.plot(
                    px,
                    y_worst,
                    color="#d97706",
                    linestyle="--",
                    marker="^",
                    markersize=4.5,
                    linewidth=1.6,
                    label="Worst-Year Uptime (e=mid)",
                )

            ax.plot(
                px,
                py,
                color="#0f766e",
                marker="o",
                markersize=6,
                linewidth=2.5,
                zorder=5,
                label=f"Pareto Frontier ({len(pareto)} designs)",
            )

        if (
            target_design is not None
            and target_design.get(x_metric) is not None
            and target_design.get(y_metric) is not None
        ):
            tx = float(target_design[x_metric])
            ty = float(target_design[y_metric])
            ax.scatter(
                [tx],
                [ty],
                marker="*",
                s=230,
                color="#facc15",
                edgecolor="#7f1d1d",
                linewidth=1.2,
                zorder=7,
                label=f"Target Design ({target_design['pv_wp']} Wp / {target_design['battery_wh']} Wh)",
            )

        if y_metric in ("uptime_pct", "worst_year_uptime_pct"):
            ax.axhline(
                target_uptime_pct,
                color="#dc2626",
                linestyle=":",
                linewidth=1.5,
                label=f"Target Uptime ({target_uptime_pct:.1f}%)",
            )
        elif x_metric in ("uptime_pct", "worst_year_uptime_pct"):
            ax.axvline(
                target_uptime_pct,
                color="#dc2626",
                linestyle=":",
                linewidth=1.5,
                label=f"Target Uptime ({target_uptime_pct:.1f}%)",
            )

        if x_metric == "capex":
            ax.xaxis.set_major_formatter(FuncFormatter(lambda x, _: f"{x:,.0f}"))
        if y_metric == "capex":
            ax.yaxis.set_major_formatter(FuncFormatter(lambda y, _: f"{y:,.0f}"))

        ax.set_xlabel(f"{x_spec.label} ({x_spec.unit}) [{x_spec.direction}]")
        ax.set_ylabel(f"{y_spec.label} ({y_spec.unit}) [{y_spec.direction}]")
        ax.set_title(f"Pareto Trade-Off Curve: {x_spec.label} vs. {y_spec.label}")
        ax.grid(True, linestyle="--", alpha=0.35)
        ax.legend(loc="best", fontsize=8.5, framealpha=0.92)
        fig.tight_layout()
        return fig_to_data_uri(fig)
    except Exception:
        plt.close(fig)
        raise


def render_battery_stress_chart(
    battery_trace_wh: list[float],
    outage_hours: list[bool],
    years: list[int],
    design: dict[str, Any],
    worst_year: int | None,
) -> str:
    """Plot hourly battery SoC (%) during the cloudiest year for the target design."""
    cap_wh = float(design["battery_wh"])
    soc_slice: list[float] = []
    outage_idx: list[int] = []

    for idx, val_wh in enumerate(battery_trace_wh):
        if worst_year is None or years[idx] == worst_year:
            hr_pos = len(soc_slice)
            soc_pct = (val_wh / cap_wh) * 100.0 if cap_wh > 0 else 0.0
            soc_slice.append(soc_pct)
            if outage_hours[idx]:
                outage_idx.append(hr_pos)

    fig, ax = plt.subplots(figsize=(10.5, 4.0))
    try:
        yr_label = str(worst_year) if worst_year is not None else "Full Record"
        if not soc_slice:
            ax.text(0.5, 0.5, f"No battery trace data for year {yr_label}", ha="center", va="center")
            ax.set_title(f"Hourly Battery Stress Trace — Year {yr_label}")
            fig.tight_layout()
            return fig_to_data_uri(fig)

        days_axis = [i / 24.0 for i in range(len(soc_slice))]
        ax.plot(days_axis, soc_slice, color="#0284c7", linewidth=0.9, label="Battery State of Charge (%)")

        if outage_idx:
            out_x = [i / 24.0 for i in outage_idx]
            out_y = [soc_slice[i] for i in outage_idx]
            ax.scatter(
                out_x,
                out_y,
                color="#dc2626",
                s=18,
                zorder=5,
                label=f"Outage Hours ({len(outage_idx)})",
            )

        min_soc = min(soc_slice)
        ax.set_xlabel(f"Day of Year ({yr_label})")
        ax.set_ylabel("Battery State of Charge (%)")
        ax.set_ylim(-3, 105)
        ax.set_title(
            f"Hourly Battery Stress Trace — Year {yr_label} "
            f"({design['pv_wp']} Wp PV / {design['battery_wh']} Wh Battery | "
            f"Min SoC: {min_soc:.1f}%, Outages: {len(outage_idx)} h)"
        )
        ax.grid(True, linestyle="--", alpha=0.35)
        ax.legend(loc="lower left", fontsize=8.5, framealpha=0.92)
        fig.tight_layout()
        return fig_to_data_uri(fig)
    except Exception:
        plt.close(fig)
        raise
