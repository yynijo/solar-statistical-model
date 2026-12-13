# Quickstart Guide (WSL / Bash)

Run the entire solar sizing workflow inside **WSL** using an isolated Python virtual environment. Every command below outputs a **single self-contained clickable HTML report** (no external CSV, JSON, or PNG files).

---

## 1. CLI Arguments Reference

### Main Pipeline (`python -m solar_pipeline`)
Always outputs **`outputs/<site_id>/site_report.html`** with all charts included.

#### A. Required Input (Set per Site)
| Argument | Default | Meaning |
| :--- | :--- | :--- |
| `--config` | *(required)* | Path to the site configuration YAML file (e.g. `configs/terban_rt22.yaml`). |

#### B. Customizable Analysis & Constraint Flags (Change Anytime)
| Argument | Default | Meaning |
| :--- | :--- | :--- |
| `--x-metric` | From YAML (`capex`) | Pareto X-axis metric: `uptime_pct`, `capex`, `worst_year_uptime_pct`, `solar_offset_pct`, `payback_years`, `roof_area_m2`, or `grid_fallback_kwh_year`. |
| `--y-metric` | From YAML (`uptime_pct`) | Pareto Y-axis metric (same 7 choices as `--x-metric`). |
| `--max-roof-area` | From YAML (`12.0`) | Maximum solar panel footprint in m² (`pv_wp / 160` at 16% efficiency). |
| `--max-capex` | `none` | Maximum total hardware budget cap (local currency) before Pareto sorting. |
| `--min-uptime` | `none` | Minimum overall midpoint uptime percentage (`0–100`) required to keep a design. |

#### C. Execution Flags (Leave Default Unless Needed)
| Argument | Default | Meaning |
| :--- | :--- | :--- |
| `--replot-only` | `false` | Reads cached grid simulation data from `outputs/<site_id>/site_report.html` to re-filter limits, swap axes, and rebuild the HTML without re-running hourly simulations. |
| `--verbose` | `false` | Prints detailed ingestion QC counts, feasible/Pareto counts, and per-stage latency timings (seconds). |

---

### Optional One-Off Analysis Scripts

* **Appendix A — Supplementary Statistical Suite (`python -m solar_pipeline.supplementary`):**
  Always outputs **`outputs/<site_id>/supplementary_report.html`** (including a beginner-friendly **Glossary & Concepts** tab).

  | Category | Argument | Default | Meaning |
  | :--- | :--- | :--- | :--- |
  | **Required** | `--config` | *(required)* | Site YAML config providing the irradiance CSV and daily load `E`. |
  | **Customizable** | `--bad-day-threshold` | `4.0` | Daily Peak Sun Hours (`Sp`, kWh/m²/day) cutoff below which a day is flagged as "Bad". |

* **Appendix B — Pre-Study IoT Daytime Load-Shifting Check (`python scripts/prestudy_iot_validation.py`):**
  * **No CLI arguments.** Runs directly against the fixed Terban reference logs (`reference_data/IOT-data-location 5.xlsx` and `IOT-data-location 9.xlsx`) and always outputs **`outputs/prestudy/iot_prestudy_report.html`** (including a beginner-friendly **Glossary & Concepts** tab).
  * **Single Purpose:** Proves the value of **daytime load shifting**—showing that both Location 5 and Location 9 waste **~48–50% of prime daytime sunlight** (throttled when `battery_soc >= 99%` and `pv_current < 0.1 A`) because their LED loads run only at night, directly justifying why `daytime_shifted` pumping dramatically lowers battery requirements.

---

## 2. Clean Architecture: One-Off Analysis vs. Repeatable Pipeline

```text
  ONE-OFF ANALYSIS (Run once to justify model assumptions; decoupled from core)
  ├── scripts/prestudy_iot_validation.py ──▶ outputs/prestudy/iot_prestudy_report.html
  │      (Proves ~48–50% daytime wasted sunlight -> justifies daytime_shifted load)
  └── python -m solar_pipeline.supplementary ──▶ outputs/<site_id>/supplementary_report.html
         (Shows why hourly replay beats binary Good/Bad-day formulas)

  REPEATABLE PIPELINE (Run for Terban or any new location)
  └── python -m solar_pipeline --config configs/<site>.yaml ──▶ outputs/<site_id>/site_report.html
```

* `src/solar_pipeline/` has **zero runtime dependency** on `scripts/`, `reference_data/`, or `openpyxl`.
* Core simulation kernels use **readable Python `for` loops** for straightforward verification and stage-latency measurement.

---

## 3. WSL Environment Setup (One-Time Setup)

Open your **WSL (Ubuntu/Bash)** terminal and move into the repository:

```bash
cd /mnt/c/Users/neoye/Downloads/solar-statistical-model
```

> **Note:** Creating `.venv-wsl` keeps WSL's Linux environment separate from any Windows `.venv` in the folder. Package installation is a **one-time setup**; in future WSL sessions you only need `source .venv-wsl/bin/activate`.

### Option A: Using `uv` (Recommended)
```bash
uv venv .venv-wsl --python 3.11
source .venv-wsl/bin/activate
uv pip install -e ".[all]"
```

### Option B: Standard `venv` + `pip`
```bash
python3 -m venv .venv-wsl
source .venv-wsl/bin/activate
python -m pip install --upgrade pip
pip install -e ".[all]"
```

*(Use `".[dev]"` instead of `".[all]"` if you want core sizing + tests without Appendix B's Excel dependencies.)*

---

## 4. Running the Entire Workflow in WSL

### Step 1 — Run the Automated Test Suite
```bash
pytest -v
```

### Step 2 — Run the One-Off Analysis Scripts (Optional / Reference)
```bash
# Appendix B: Prove ~48–50% wasted daytime sunlight on Terban IoT logs (no flags)
python scripts/prestudy_iot_validation.py

# Appendix A: Run Wald-Wolfowitz, Chi-Squared, trend t-test & binary autonomy table
python -m solar_pipeline.supplementary --config configs/terban_rt22.yaml
```

### Step 3 — Run the Repeatable Sizing Pipeline
*(Run without `--replot-only` whenever you change YAML simulation inputs such as `daily_load_wh` or `load_schedule`; use `--replot-only` when only changing axes or roof/budget/uptime limits.)*
```bash
# Full run (with latency breakdown printed)
python -m solar_pipeline --config configs/terban_rt22.yaml --verbose

# Instant re-plot from embedded HTML data (tighter 8 m^2 roof limit, Roof vs. Worst-Year Uptime)
python -m solar_pipeline --config configs/terban_rt22.yaml \
  --x-metric roof_area_m2 --y-metric worst_year_uptime_pct \
  --max-roof-area 8.0 --replot-only

# Instant re-plot with budget cap (Rp 11,000,000) and minimum 95% uptime
python -m solar_pipeline --config configs/terban_rt22.yaml \
  --x-metric capex --y-metric grid_fallback_kwh_year \
  --max-capex 11000000 --min-uptime 95.0 --replot-only
```

### Step 4 — Open the Clickable HTML Reports from WSL
```bash
explorer.exe outputs/terban_rt22/site_report.html
explorer.exe outputs/terban_rt22/supplementary_report.html
explorer.exe outputs/prestudy/iot_prestudy_report.html
```

### Onboarding Any New Site
1. Put your hourly irradiance CSV (`YEAR,MO,DY,HR,ALLSKY_SFC_SW_DWN`) in `data/`.
2. Copy `configs/template_site.yaml` to `configs/<new_site>.yaml` and update `site`, `demand`, `costs`, and `search_grid`.
3. Run `python -m solar_pipeline --config configs/<new_site>.yaml --verbose` and open `outputs/<new_site>/site_report.html`.
