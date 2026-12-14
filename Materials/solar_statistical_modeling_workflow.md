# Reproducible Solar Panel & Battery Sizing Pipeline: Hourly Simulation & Pareto Trade-Off Guide

## 1. Project Objective & Methodology

### Objective
This project builds a reusable Python tool to help plan **how much solar panel capacity and battery storage a site needs** to power its daily electricity demand reliably, while also helping readers **compare different ways of solving a solar-sizing problem**. Instead of returning a single fixed answer, the main tool produces a **trade-off curve with realistic performance ranges** (for example, System Cost vs. Uptime) so decision-makers can compare options and pick the best design for their budget and reliability goals at any location.

### Methodology
1. **Check Weather Stability:** Before sizing anything, the pipeline checks whether historical sunlight at the site has stayed consistent over time and tests whether earlier years of weather accurately predict recent years.
2. **Replay Hourly Sunlight:** Using real multi-year hourly sunlight records and the site's daily power schedule, the pipeline simulates hundreds of solar-and-battery combinations hour by hour—naturally capturing rainy seasons, multi-day cloudy spells, and daytime vs. nighttime demand.
3. **Output a Range-Based Trade-Off Curve:** For every candidate design, the pipeline calculates an expected performance range (spanning conservative to optimistic hardware efficiency, plus worst-year weather) and plots the **Pareto frontier** of best-value options, with axes that can be swapped easily depending on which metric matters most.

Predicting how a future solar installation will perform is an **analytic study**—there is no finite, unchanging population to sample from, and real weather is not in strict "statistical control" because seasons, multi-day storm clusters, and multi-year shifts exist. Consequently, we chose **not** to base our sizing on formal confidence intervals, p-values, or textbook formulas that assume independent and identically distributed (i.i.d.) days, as doing so on future uptime creates a false sense of certainty when those assumptions fail. Likewise, while traditional Good-day vs. Bad-day hypothesis tests (such as Wald-Wolfowitz and Chi-Squared) can diagnose whether weather clusters, we chose not to size the system from binary Good/Bad day counts because splitting days at one cutoff discards partial solar charging on cloudy days, ignores how larger panels shrink battery needs, and misses hourly demand timing. Instead, our main pipeline replays real hourly weather directly (preserving clustering and extreme years naturally), checks stability with a holdout backtest, and plots range-based Pareto trade-off curves—while keeping the traditional statistical tests in **Appendix A** as a supplementary comparison suite.

> **Reference Site:** **Pokmair RT 22 (Terban Village, Yogyakarta, Indonesia)**—a 32-household community water pump—serves as the built-in example configuration.

---

## 2. Required Inputs & Site Configuration

Every run of the pipeline requires exactly **two inputs**:
1. A prepared **hourly irradiance CSV** (e.g., `Terban_irradiance.csv`: `2014-01-10` to `2024-01-10`, $87,672$ hourly rows / $N = 3,653$ complete days), and
2. A **site configuration `.yaml` file** defining the site's load, roof limit, unit costs, and Pareto axes.

### 2.1 Irradiance CSV Table Headers (`Terban_irradiance.csv` format)
| Header | Type & Unit | Description |
| :--- | :--- | :--- |
| `YEAR` | Integer | 4-digit calendar year in local time |
| `MO` | Integer (`1–12`) | Month of year |
| `DY` | Integer (`1–31`) | Day of month |
| `HR` | Integer (`0–23`) | Hour of day in local time |
| `ALLSKY_SFC_SW_DWN` | Float ($\text{Wh/m}^2$) | Hourly downward solar irradiance (missing values encoded as `-999`) |

### 2.2 Site Configuration Schema (`configs/<site_id>.yaml`)
All sizing parameters follow `Project Brief.pdf` (Pages 6–7) directly:

```yaml
site:
  id: "terban_rt22"
  name: "Pokmair RT 22, Terban Village, Yogyakarta"
  irradiance_csv: "../Terban_irradiance.csv"

demand:
  daily_load_wh: 3000.0                # E: Target site daily load from on-site survey (e.g. 750 W * 4 hrs)
  load_schedule: "daytime_shifted"     # uniform | night_heavy | daytime_shifted | custom
  hourly_weights: null                 # Used when load_schedule == "custom" (24 weights summing to 1.0)

system_assumptions:                    # Strictly from Project Brief.pdf Appendix (Pages 6–7)
  efficiency_e_range: [0.70, 0.75, 0.80]  # [low, midpoint, high] system efficiency e
  panel_stc_efficiency: 0.16           # Polycrystalline panel efficiency (Area = m / 160 m^2)
  max_roof_area_m2: 12.0               # Site roof area limit from survey (null = no limit)
  system_voltage: 12.0                 # Battery bank voltage V_b (12V or 24V) for Ah reporting

costs:
  pv_cost_per_wp: 5250.0               # Local currency per Wp (e.g. Rp 5,250/Wp for 120 Wp panel in Table 1)
  battery_cost_per_wh: 2067.0          # Local currency per Wh (e.g. Rp 2,067/Wh for 12V 200Ah in Table 2)
  grid_tariff_per_kwh: 1444.70         # Local grid electricity rate for payback calculation

search_grid:
  pv_wp_range: [400, 2000, 100]        # [min_wp, max_wp, step_wp]
  battery_wh_range: [1200, 12000, 600] # [min_wh, max_wh, step_wh]
  target_uptime: 0.99                  # Highlight designs meeting >= 99.0% uptime

weather_validation:
  holdout_years: 3                     # Most recent complete years held out for "Past Predicts Recent" check

pareto:
  x_metric: "capex"                    # Easily swapped via YAML or --x-metric CLI flag
  y_metric: "uptime_pct"               # Easily swapped via YAML or --y-metric CLI flag
  show_uncertainty_band: true          # Shade efficiency range [e=0.70..0.80] & overlay worst-year curve
```

---

## 3. Making Raw Data Usable (`ingest.py`)

Before running the weather check and hourly simulation, the ingestion step cleans the prepared irradiance CSV into analysis-ready hourly and daily tables:

1. **Skip metadata headers & handle missing values:**
   - Skip the header block at the top of the CSV until `YEAR,MO,DY,HR,ALLSKY_SFC_SW_DWN`.
   - Treat placeholder error codes (such as `-999`) as missing values, drop incomplete days that have fewer than 24 valid hourly readings, and sort chronologically.
2. **Compute daily Peak Sun Hours ($S_p$):**
   - Sum hourly irradiance over each complete day and divide by $1,000\text{ W/m}^2$ (one peak sun, per `Project Brief.pdf` p. 6):
     $$S_{p,d} = \frac{1}{1000} \sum_{h=0}^{23} I_{d,h} \quad (\text{kWh/m}^2/\text{day})$$
3. **Identify complete calendar years:**
   - Flag partial start/end years (fewer than 360 valid days, such as `2014` and `2024` in `Terban_irradiance.csv`) so annual weather checks only compare full 12-month years, while keeping all complete days for the hourly simulation.
4. **Save a data-quality summary:**
   - Log retained hours, complete days, complete years, and dropped/missing rows into `summary.json`.

---

## 4. Pipeline Architecture & 3-Stage Methodology

```text
           [Prepared Irradiance CSV] + [Site YAML Config]
                                 │
                                 ▼
         [Stage 1: Data Prep & Weather Validation (ingest.py, validate.py)]
          ├── Clean hourly irradiance & compute daily Peak Sun Hours (Sp)
          ├── Check A: Annual average Sp & worst 3-day sunlight visual check
          └── Check B: "Past Predicts Recent" chronological holdout backtest
                                 │
                                 ▼
         [Stage 2: Project-Brief Hourly Simulation (simulate.py)]
          ├── Replay all T hours for every (PV Wp, Battery Wh) across e = [0.70, 0.75, 0.80]
          ├── Track hourly battery level (0 to V_b * c), outages & wasted sunlight
          └── Compute year-by-year uptime range (worst / median / best year)
                                 │
                                 ▼
         [Stage 3: Configurable Pareto Frontier with Ranges (pareto.py)]
          ├── Filter designs exceeding max_roof_area_m2
          ├── Extract Pareto frontier for chosen (x_metric, y_metric) + range bands
          └── Export plots, grid_results.csv, pareto_frontier.csv & site_report.md
```

### Stage 1 — Data Prep & Weather Representativeness Check (`ingest.py`, `validate.py`)
Replaying historical sunlight assumes past weather is a fair guide for near-term future weather. Stage 1 checks this directly with two transparent evaluations:
1. **Long-Term Direction & Extreme-Spell Check:**
   - Across all complete calendar years (`2015–2023` for Terban), plots both **annual average daily $S_p$** and **each year's lowest 3-day rolling sunlight total** (`01_climate_and_backtest.png`) to check whether sunlight is stable or worsening over time.
2. **"Past Predicts Recent" Holdout Backtest:**
   - Splits complete historical years chronologically into an **earlier window** (e.g., `2015–2020`) and a **recent holdout window** (the most recent `holdout_years = 3` complete years, e.g., `2021–2023`).
   - Finds the lowest-cost design that meets `target_uptime` (e.g. $99.0\%$) on the earlier window, then tests that *exact* design on the unseen recent years:
     * **Pass:** Actual holdout uptime stays within the model's reported uncertainty range (`[e=0.70 .. e=0.80]` / worst-year band), showing historical replay with range bounds generalizes reliably to unseen years.
     * **Weather-Shift Warning:** If actual holdout uptime drops below the conservative bound, the pipeline flags a warning advising sizing to `worst_year_uptime_pct` or the conservative $e = 0.70$ curve.

### Stage 2 — Simplified `Project Brief.pdf` Hourly Energy-Balance Simulation (`simulate.py`)
All equations follow `Project Brief.pdf` (Pages 6–7) strictly:
1. **Hourly Solar Harvest ($G_t$), Panel Area ($A$), and Battery Capacity ($B$):**
   $$G_t = m \times \frac{I_t}{1000} \times e, \qquad A = \frac{m}{0.16 \times 1000} = \frac{m}{160}\text{ m}^2, \qquad B = V_b \times c$$
   where $m$ is solar panel capacity ($\text{Wp}$), $I_t$ is hourly irradiance ($\text{Wh/m}^2$), $e \in [0.70, 0.80]$ is system efficiency, and hourly load $D_t = E \cdot w_{t \bmod 24}$ follows the site's `load_schedule`.
2. **Simple Hourly Battery Balance:**
   $$\text{Battery}_t = \text{clip}\!\left(\text{Battery}_{t-1} + G_t - D_t,\; 0,\; B\right)$$
   * When $\text{Battery}_{t-1} + G_t - D_t > B$, the battery is full and extra generation is logged as **wasted sunlight** (`curtailment_pct`).
   * When $\text{Battery}_{t-1} + G_t - D_t < 0$, the battery is empty and the shortfall is logged as an **outage / grid backup hour**.
3. **Range-Based Metrics for Every Candidate:**
   Every `(m, B)` combination is simulated across all three efficiency levels in `efficiency_e_range` (`0.70`, `0.75`, `0.80`), recording midpoint metrics plus the **efficiency range** (`uptime_low_e_pct` to `uptime_high_e_pct`) and **year-to-year weather range** (`worst_year_uptime_pct`, `median_year_uptime_pct`, `best_year_uptime_pct`). All candidates are saved to `grid_results.csv`.

### Stage 3 — Configurable Pareto Frontier with Uncertainty Ranges (`pareto.py`)
1. **Constraint Filtering:** Excludes candidates whose roof footprint $A = m / 160$ exceeds `max_roof_area_m2`.
2. **Non-Dominated Pareto Extraction:** For any chosen `(x_metric, y_metric)` pair (respecting each metric's `minimize` or `maximize` direction), keeps only designs where no other feasible design improves one axis without worsening the other.
3. **Range-Based Trade-Off Plot & Milestone Table:**
   - Plots the midpoint ($e = 0.75$) Pareto frontier with a **shaded uncertainty band** spanning `e = 0.70` (conservative) to `e = 0.80` (optimistic), overlaid with the **worst-year curve**.
   - Outputs a concise decision table at key milestones (e.g., `95%`, `99%` target, `99.5%`, `100%` uptime) showing Cost, PV $\text{Wp}$, Roof $\text{m}^2$, Battery $\text{Wh}/\text{Ah}$, **Uptime Range `[e=0.70 .. e=0.80]`**, and **Worst-Year Uptime**.

---

## 5. Customizing Pareto Curve Metrics (User Guide)

Because Stage 2 computes and stores **all** performance metrics for every `(PV, Battery)` candidate in `grid_results.csv`, you can change which trade-off the Pareto curve displays anytime without re-running the hourly simulation.

### 5.1 Supported Built-In Metrics Catalog
| Metric Key | Unit | Optimization Direction | Meaning |
| :--- | :--- | :--- | :--- |
| `uptime_pct` | `%` | `maximize` | Overall % of demand hours fully served (at midpoint $e = 0.75$) |
| `capex` | Currency (e.g. `Rp`) | `minimize` | Total panel + battery hardware cost |
| `worst_year_uptime_pct` | `%` | `maximize` | Uptime % in the single cloudiest complete year on record |
| `solar_offset_pct` | `%` | `maximize` | Percentage of total annual $\text{kWh}$ demand supplied by solar |
| `payback_years` | Years | `minimize` | Simple payback time (`capex / annual_grid_savings`) |
| `roof_area_m2` | $\text{m}^2$ | `minimize` | Solar panel footprint ($m / 160\text{ m}^2$) |
| `grid_fallback_kwh_year` | $\text{kWh/yr}$ | `minimize` | Average annual unserved / grid-backup energy required |

### 5.2 Three Ways to Change the Pareto Curve & Constraint Filters

1. **Method 1 — Edit `configs/<site_id>.yaml` (Persistent Default):**
   Change `x_metric` and `y_metric` under `pareto:` (or `max_roof_area_m2` under `system_assumptions:`) to any two keys from Section 5.1:
   ```yaml
   pareto:
     x_metric: "roof_area_m2"
     y_metric: "worst_year_uptime_pct"
   ```

2. **Method 2 — Pass Axes & Constraint Filters in the Terminal (Instant Re-Plot):**
   Pass `--x-metric`, `--y-metric`, and area/budget/uptime constraints (`--max-roof-area`, `--max-capex`, `--min-uptime`) directly when running the program. Include `--replot-only` to re-filter feasible designs, recompute the Pareto frontier, and redraw `02_pareto_frontier.png` immediately from `grid_results.csv`:
   ```powershell
   # Default: System Cost vs. Overall Uptime (with e=[0.70..0.80] & worst-year bands)
   python -m solar_pipeline --config configs/terban_rt22.yaml

   # Instant re-plot: Tighten roof area limit to 8.0 m^2 and plot Roof Area vs. Worst-Year Uptime
   python -m solar_pipeline --config configs/terban_rt22.yaml --x-metric roof_area_m2 --y-metric worst_year_uptime_pct --max-roof-area 8.0 --replot-only

   # Instant re-plot: Cap budget at Rp 11,000,000, require >= 95% uptime, and plot Cost vs. Grid Fallback
   python -m solar_pipeline --config configs/terban_rt22.yaml --x-metric capex --y-metric grid_fallback_kwh_year --max-capex 11000000 --min-uptime 95.0 --replot-only
   ```

3. **Method 3 — Add a Custom Metric (`pareto.py`):**
   Register a new formula column, label, unit, and optimization direction (`"min"` or `"max"`) in `METRICS_REGISTRY` inside `src/solar_pipeline/pareto.py`. It immediately works in YAML configs and CLI overrides.

---

## 6. Project Structure, Dependencies & Setup (`solar_stat_model/`)

### 6.1 Directory Layout
```text
solar_stat_model/
├── pyproject.toml                   # Package metadata, dependencies, CLI entrypoint
├── requirements.txt                 # Pip-compatible dependency bounds
├── configs/
│   ├── terban_rt22.yaml             # Pokmair RT 22 example configuration
│   └── template_site.yaml           # Minimal starter template for any new location
├── reference_data/                  # Pre-study Terban IoT Excel logs (separate from main pipeline)
│   ├── IOT-data-location 5.xlsx
│   └── IOT-data-location 9.xlsx
├── scripts/
│   └── prestudy_iot_validation.py   # Appendix B: Standalone one-time IoT pre-study validation script
├── src/
│   └── solar_pipeline/
│       ├── __init__.py
│       ├── config.py                # YAML loader & input validation
│       ├── ingest.py                # Irradiance CSV cleaning & daily Sp aggregation
│       ├── validate.py              # Annual trend & "Past Predicts Recent" holdout backtest
│       ├── simulate.py              # Stage 2: Project-Brief hourly battery simulation
│       ├── pareto.py                # Stage 3: Configurable Pareto frontier & METRICS_REGISTRY
│       ├── visualize.py             # Climate/backtest, Pareto range curve & worst-year trace
│       ├── report.py                # Exports summary.json, CSV tables & site_report.md
│       ├── supplementary.py         # Appendix A: Standalone Good/Bad-day statistical suite
│       └── cli.py                   # CLI entrypoint & build_arg_parser() (axes + area/constraint flags)
├── tests/
│   ├── test_ingest.py               # Missing values (-999), incomplete days & complete years
│   ├── test_validate.py             # Chronological holdout backtest & shift-warning logic
│   ├── test_simulate.py             # Project-Brief energy balance & range generation
│   ├── test_pareto.py               # Pareto dominance, constraint filtering & build_arg_parser()
│   └── test_supplementary.py        # Appendix A Wald-Wolfowitz, Chi-squared & trend checks
└── outputs/
    └── <site_id>/                   # Generated JSON, CSV tables, Markdown report & PNG charts
```

> **CLI Architecture Note (`build_arg_parser()`):** Defining a dedicated `build_arg_parser()` helper inside `cli.py` using Python's built-in `argparse` validates `--x-metric` / `--y-metric` against `METRICS_REGISTRY`, enforces valid numeric bounds on `--max-roof-area` / `--max-capex` / `--min-uptime`, and cleanly merges terminal overrides onto `SiteConfig` before execution—keeping argument handling out of core simulation modules with zero extra dependencies.

### 6.2 Python Dependencies
* **Python Version:** `>=3.10, <3.14` (**Python 3.10–3.12 recommended** inside an isolated `.venv` for clean binary wheel installation on Windows).

| Package | Version Bound | Purpose |
| :--- | :--- | :--- |
| `numpy` | `>=1.26,<3.0` | Fast vectorized hourly energy-balance simulation |
| `pandas` | `>=2.1,<3.0` | Time-series cleaning, daily aggregation, and CSV I/O |
| `scipy` | `>=1.11,<2.0` | Statistical distributions ($t$, $z$, $\chi^2$) for the Appendix A supplementary module |
| `matplotlib` | `>=3.8,<4.0` | Plotting climate/backtest, Pareto range curves, and battery traces |
| `PyYAML` | `>=6.0,<7.0` | Loading per-site `.yaml` configuration files |
| `openpyxl` *(pre-study)* | `>=3.1,<4.0` | Reading `.xlsx` IoT logs in the standalone Appendix B pre-study script |
| `pytest` *(dev)* | `>=8.0` | Automated unit and sanity-check tests |

#### `requirements.txt`
```text
numpy>=1.26,<3.0
pandas>=2.1,<3.0
scipy>=1.11,<2.0
matplotlib>=3.8,<4.0
PyYAML>=6.0,<7.0
openpyxl>=3.1,<4.0
pytest>=8.0
```

#### `pyproject.toml`
```toml
[build-system]
requires = ["setuptools>=68.0"]
build-backend = "setuptools.build_meta"

[project]
name = "solar-stat-model"
version = "0.1.0"
description = "Reproducible hourly simulation and range-based Pareto sizing pipeline for solar PV and battery storage."
requires-python = ">=3.10,<3.14"
dependencies = [
    "numpy>=1.26,<3.0",
    "pandas>=2.1,<3.0",
    "scipy>=1.11,<2.0",
    "matplotlib>=3.8,<4.0",
    "PyYAML>=6.0,<7.0",
]

[project.optional-dependencies]
dev = ["pytest>=8.0"]
prestudy = ["openpyxl>=3.1,<4.0"]

[project.scripts]
solar-pipeline = "solar_pipeline.cli:main"

[tool.setuptools.packages.find]
where = ["src"]
```

### 6.3 Environment Installation Instructions

#### Option A: Using `uv` (Recommended — Isolated `.venv`)
**Windows (PowerShell):**
```powershell
cd c:\Users\neoye\Downloads\Materials\solar_stat_model
uv venv .venv --python 3.10
.\.venv\Scripts\Activate.ps1
uv pip install -e ".[dev]"
```

**macOS / Linux (Bash):**
```bash
cd /path/to/Materials/solar_stat_model
uv venv .venv --python 3.10
source .venv/bin/activate
uv pip install -e ".[dev]"
```

#### Option B: Standard `venv` + `pip`
**Windows (PowerShell):**
```powershell
cd c:\Users\neoye\Downloads\Materials\solar_stat_model
py -3.10 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
pip install -e . --no-build-isolation
```

**macOS / Linux (Bash):**
```bash
cd /path/to/Materials/solar_stat_model
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
pip install -e . --no-build-isolation
```

---

## 7. Operational Instructions, Testing & Output Artifacts

### 7.1 Running the Pipeline & CLI Flags
```powershell
python -m solar_pipeline --config configs/terban_rt22.yaml --x-metric capex --y-metric uptime_pct --max-roof-area 12.0
```

| CLI Flag | Default | Description |
| :--- | :--- | :--- |
| `--config` | *(required)* | Path to the site YAML config (`configs/<site_id>.yaml`) |
| `--x-metric` | From YAML | Override Pareto X-axis metric key (Section 5.1) |
| `--y-metric` | From YAML | Override Pareto Y-axis metric key (Section 5.1) |
| `--max-roof-area` | From YAML | Override maximum roof area constraint in $\text{m}^2$ before Pareto extraction |
| `--max-capex` | `none` | Maximum CAPEX budget ceiling (local currency) to filter feasible designs |
| `--min-uptime` | `none` | Minimum `uptime_pct` threshold (`0–100`) to filter feasible designs |
| `--replot-only` | `false` | Re-filter constraints, recompute Pareto frontier & redraw charts from `grid_results.csv` |
| `--output-dir` | `outputs/<site_id>` | Override output folder |
| `--skip-plots` | `false` | Skip PNG chart generation |
| `--verbose` | `false` | Print detailed QC, backtest, and Pareto logs |

### 7.2 Onboarding Any New Location (3 Steps)
1. **Place your prepared irradiance CSV** (`YEAR, MO, DY, HR, ALLSKY_SFC_SW_DWN`) in your data folder.
2. **Create a site config** by copying `configs/template_site.yaml` to `configs/<new_site>.yaml` and filling in `irradiance_csv`, `daily_load_wh`, `load_schedule`, `max_roof_area_m2`, `costs`, and `search_grid`.
3. **Run the pipeline** (`python -m solar_pipeline --config configs/<new_site>.yaml`) and inspect `outputs/<new_site>/02_pareto_frontier.png`, `01_climate_and_backtest.png`, and `site_report.md`. Re-filter area/budget constraints or swap metric pairs anytime with `--x-metric`, `--y-metric`, `--max-roof-area`, `--max-capex`, `--min-uptime`, and `--replot-only`.

### 7.3 Automated Verification (`pytest`)
```powershell
pytest -v
```
The test suite verifies:
* **Data cleaning (`test_ingest.py`):** Handles `-999` missing values, drops incomplete days, and separates complete calendar years cleanly.
* **Weather Validation (`test_validate.py`):** Verifies the chronological train/holdout split for the "Past Predicts Recent" backtest and confirms the weather-shift warning triggers on synthetic cloudier holdout years.
* **Simulation & Ranges (`test_simulate.py`):** Verifies battery levels stay in $[0, V_b \times c]$, confirms monotonic uptime across $e = [0.70, 0.75, 0.80]$, and checks Terban summary stats ($N = 3,653$ days, mean $S_p = 5.1147\text{ kWh/m}^2/\text{day}$).
* **Pareto & CLI Logic (`test_pareto.py`):** Confirms non-dominated sorting works for all 7 built-in metrics, tests `--max-roof-area` / `--max-capex` / `--min-uptime` filtering, and validates `build_arg_parser()` plus `--replot-only` metric swapping.

### 7.4 Output Artifacts (`outputs/<site_id>/`)
| Artifact | Format | Contents |
| :--- | :--- | :--- |
| `summary.json` | JSON | Data-quality counts, weather backtest verdict, and milestone Pareto ranges |
| `site_report.md` | Markdown | Plain-language site summary, weather validation result, recommended design ranges, and chart links |
| `grid_results.csv` | CSV | Full simulation results across every `(PV Wp, Battery Wh)` pair and efficiency level |
| `pareto_frontier.csv` | CSV | Non-dominated optimal designs (with efficiency & year-to-year ranges) for selected `(x_metric, y_metric)` |
| `01_climate_and_backtest.png` | PNG | Annual average $S_p$, worst 3-day sunlight per year, and "Past Predicts Recent" holdout comparison |
| `02_pareto_frontier.png` | PNG | Configurable Pareto curve with shaded $e \in [0.70, 0.80]$ band and worst-year curve |
| `03_battery_stress_year.png` | PNG | Hourly battery level trace during the worst historical year for the target design |

---

## 8. Key Assumptions & Practical Limitations
* **Simplified `Project Brief.pdf` Battery & Loss Model:** Uses a single lumped system efficiency $e \in [0.70, 0.80]$ and full battery capacity $B = V_b \times c$ directly from `Project Brief.pdf` (Pages 6–7) to keep the pipeline transparent and easy to audit. Prior inspection of local Terban pilot logs (`IOT-data-location 5.xlsx` & `9.xlsx`) served as a one-time pre-study confirmation that $e \in [0.70, 0.80]$ is realistic locally; IoT logs are intentionally excluded from the repeatable pipeline because new locations lack pre-installation telemetry and LED-only pilot loads do not transfer to other sites.
* **Panel Tilt & Orientation Excluded (Unverifiable):** Horizontal satellite irradiance (`ALLSKY_SFC_SW_DWN`) is used directly without panel tilt modeling because site photos and tilt-angle measurements are unavailable to verify panel angles.
* **Historical Weather Representativeness:** Verified using the annual trend check and "Past Predicts Recent" holdout backtest; while this tests stability across recent years, unprecedented future climate shifts outside the historical record remain possible.
* **Site-Specific Daily Load ($E$):** Daily load is assumed repeatable from the target site's own on-site survey; seasonal demand spikes should be handled either by sizing with peak-season $E$ or relying on physical buffers (such as Terban's elevated water storage tanks).
* **Grid Step Resolution vs. Commercial Hardware:** Evaluating a uniform `(PV Wp, Battery Wh)` grid keeps the pipeline fast and portable across locations; final procurement should round the chosen Pareto design to available commercial panel and battery sizes (such as `Project Brief.pdf` Tables 1–3).

---

## Appendix A — Supplementary Statistical Methods (Alternative Comparison Suite)

While our main 3-stage pipeline uses **hourly weather replay and Pareto trade-off curves**, it is useful to compare that approach against traditional statistical hypothesis tests and binary Good-day vs. Bad-day battery sizing (from *FACT Statistical Approaches* and `Project Brief.pdf`). This appendix documents those methods as a **standalone supplementary module** you can execute anytime for side-by-side comparison without changing the main pipeline's sizing outputs.

### A.1 Executing the Supplementary Suite
Run the supplementary statistical module independently on any configured site:
```powershell
python -m solar_pipeline.supplementary --config configs/terban_rt22.yaml
```
This exports two comparison artifacts into `outputs/<site_id>/`:
* `supplementary_stats.json` — Results of the annual trend $t$-test, Bad-day probability, Chi-Squared homogeneity test, and Wald-Wolfowitz runs test.
* `supplementary_autonomy.csv` — Naive independent-day uptime ($1 - p^{n+1}$) vs. empirical Bad-day spell uptime for $n = 0 \dots 6$ backup days.

### A.2 Supplementary Methods Explained (With Terban Benchmark Results)

1. **Good-Day vs. Bad-Day Cutoff & Naive Probability ($1 - p^{n+1}$):**
   - Marks a day as "Bad" ($X_i = 1$) if daily Peak Sun Hours fall below a threshold (e.g. $S_p < 4.00\text{ kWh/m}^2/\text{day}$, roughly the bottom $10\%$ of days), and "Good" ($X_i = 0$) otherwise.
   - On Terban ($N = 3,653$ days), $373$ days are Bad ($\hat{p} = 10.21\%$). If you naively assume every day's weather is an independent coin flip, the chance of outlasting a $1$-day backup buffer ($1 - \hat{p}^2$) looks like $98.96\%$.
2. **Wald-Wolfowitz Runs Test (Checking If Cloudy Days Cluster):**
   - Counts how many unbroken streaks ("runs") of Good and Bad days occur in chronological order. If storms come in multi-day fronts rather than randomly, there will be *fewer* streaks than a coin-flip sequence predicts.
   - On Terban, there are $X = 575$ streaks vs. $\mu = 670.83$ expected under independence ($|Z| = 8.70 > 1.96$, $p < 0.0001$). This confirms cloudy days cluster into multi-day spells, explaining why naive coin-flip formulas underestimate outage risk.
3. **Chi-Squared Test of Homogeneity (Checking If Storm Patterns Shift Across Years):**
   - Splits the 10-year record into 2-year blocks and compares how many Good ($G$), Single Bad ($1B$), and Multi-Day Bad ($\ge 2B$) days occurred in each period.
   - On Terban, $\chi^2 = 31.01 > 15.51$ ($df = 8$, $p = 0.0001$), showing that multi-day cloudy spells do not occur evenly across years (for example, spiking during `2022–2023`).
4. **Annual Sunlight Trend Test (Linear Regression & $t$-Test):**
   - Fits a straight line across complete calendar years' average daily Peak Sun Hours (`2015–2023` for Terban: slope $-0.0217\text{ kWh/m}^2/\text{day/yr}$, $|t| = 0.70 < 2.36$, $p = 0.509$) to check whether long-term average sunlight shows a statistically significant downward drift.
5. **Binary Bad-Day Autonomy Rule ($V_b \times c \ge (n + 0.5)E$):**
   - Counts real consecutive Bad-day spells ($287$ spells on Terban, up to $9$ days long) and calculates how many backup days $n$ keep uptime $\ge 99\%$: $n = 1$ day gives $97.65\%$ uptime ($86$ deficit days—fails), while $n = 2$ days ($60$ hours of storage) achieves $99.32\%$ ($25$ deficit days—passes).

### A.3 Why We Selected Hourly Simulation & Pareto Curves Over Appendix A
| Comparison Aspect | Supplementary Method (Appendix A) | Primary Pipeline (Stages 1–3) | Why Our Choice Works Better |
| :--- | :--- | :--- | :--- |
| **Cloudy-day solar charging** | Treats any day below cutoff (e.g. $S_p < 4.0$) as zero charging | Simulates actual hourly sunlight $G_t$ even on overcast days | Avoids over-sizing batteries caused by throwing away partial solar harvest |
| **Panel vs. battery trade-off** | Sizes battery backup days $n$ independently of panel size $m$ | Tests `(m, B)` pairs together on a Pareto curve | Shows how slightly larger panels reduce battery cost |
| **Time-of-day load schedule** | Uses daily totals only | Tracks hourly load timing (daytime vs. nighttime) | Captures how daytime usage reduces battery cycling and wasted sunlight |
| **Decision output** | One fixed cutoff rule or p-value pass/fail | Cost/Uptime trade-off curve with efficiency & worst-year ranges | Gives decision-makers transparent options and uncertainty bounds |

---

## Appendix B — Pre-Study IoT Validation Script (Standalone Reference Check)

Separate from the repeatable 3-stage sizing pipeline, the existing Terban IoT Excel logs (`reference_data/IOT-data-location 5.xlsx` and `reference_data/IOT-data-location 9.xlsx`) serve as a **one-time pre-study validation script** (`scripts/prestudy_iot_validation.py`). Running this script lets reviewers verify where our modeling assumptions came from without coupling the main pipeline to pre-existing field telemetry.

### B.1 Reference IoT Datasets & Cleaning Rules
| File | Installed System | Volume & Data Quirks | Key Columns Used |
| :--- | :--- | :--- | :--- |
| `IOT-data-location 5.xlsx` | $2 \times 100\text{ Wp}$ ($200\text{ Wp}$) PV, $12\text{V } 100\text{Ah}$ ($1,200\text{ Wh}$) battery, mosque LED lighting | $50,381$ rows ($355$ days) | `timestamp` ($\text{UTC}+7$), `pv_voltage`, `pv_current`, `battery_soc`, `energy_consumed_today` |
| `IOT-data-location 9.xlsx` | $2 \times 200\text{ Wp}$ ($400\text{ Wp}$) PV, $12\text{V } 100\text{Ah}$ ($1,200\text{ Wh}$) battery, community hall LED lighting | $39,858$ valid rows ($1,000$ trailing blank rows; $278$ missing `battery_soc` cells; $283$ days) | `timestamp` ($\text{UTC}+7$), `pv_voltage`, `pv_current`, `battery_soc`, `energy_consumed_today` |

> **Data Cleaning Note:** The pre-study script converts Unix `timestamp` values to local Yogyakarta time ($\text{UTC}+7$), strips trailing blank rows, skips rows with missing `battery_soc` during SoC filtering, and uses `energy_consumed_today` rather than `load_current` (flagged as inaccurate in `Project Brief.pdf` Page 4).

### B.2 Three Pre-Study Validation Use Cases

1. **Validating `Project Brief.pdf`'s System Efficiency Range ($e \in [0.70, 0.80]$):**
   - Filters Location 5 to active charging intervals (`battery_soc < 95%` and `pv_current > 0.5 A`) so full-battery throttling does not distort peak readings.
   - Peak observed array power reaches $167.12\text{ W} / 200\text{ Wp} = 83.6\%$ before site shading, confirming that `Project Brief.pdf`'s $e \in [0.70, 0.80]$ range accurately reflects real local Terban hardware losses.
2. **Quantifying Daytime Wasted Sunlight (Justifying Daytime Load Shifting):**
   - Measures prime daytime hours (`09:00–15:59` local time) where the battery is already full (`battery_soc >= 99%`) and the controller throttles panel current (`pv_current < 0.1 A`).
   - Shows roughly **$48\text{--}50\%$ of prime daytime solar energy is wasted** when loads run only at night—providing empirical justification for `daytime_shifted` load schedules at new locations with storage buffers (such as Terban's water tanks).
3. **One-Time Simulator Sanity Check:**
   - Replays Stage 2's hourly battery balance (`simulate.py`) on Location 5's actual hardware ($m = 200\text{ Wp}$, $B = 1,200\text{ Wh}$) and daily lighting consumption (`energy_consumed_today`), confirming that our simple `Project Brief.pdf` model reproduces the high-SoC, heavily curtailed field behavior observed in reality.

### B.3 Executing the Pre-Study Validation Script
```powershell
python scripts/prestudy_iot_validation.py
```
> **Why Kept Separate from the Main Pipeline:** New locations rarely have pre-installation IoT telemetry, and daily consumption from lighting-only pilot sites ($0.05\text{--}0.16\text{ kWh/day}$) cannot be transferred to water pumps or other site applications. Keeping IoT validation as a standalone pre-study script preserves auditability while keeping the main sizing workflow clean and portable.
