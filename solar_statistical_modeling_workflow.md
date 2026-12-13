# Solar Panel & Battery Sizing Guide: Hourly Simulation & Trade-Off Curves

## 1. Project Goal & Overview

### Goal
This project provides a reusable Python tool to figure out **how much solar panel capacity and battery storage a site needs** to power its daily electricity load reliably. Instead of returning a single fixed answer, the tool plots a **trade-off curve with realistic performance ranges** (such as System Cost vs. Uptime) so planners can compare options and pick a design that fits their budget, roof space, and reliability target.

### How the Pipeline Works
1. **Check Weather Stability:** Verifies that historical sunlight at the site has stayed steady and tests whether earlier years accurately predict recent years.
2. **Test Designs in an Hourly Sunlight Simulator:** Runs hundreds of solar-panel and battery configurations through a simulator driven by multi-year historical sunlight records and the site's hourly electricity usage pattern (how much power is needed during daytime vs. nighttime hours).
3. **Plot a Range-Based Trade-Off Curve:** Plots a trade-off curve (Pareto frontier) showing realistic upper/lower efficiency bounds and worst-year results so decision-makers can see the best-value options under different sunlight conditions and scenarios.

Depending on the time slice being analyzed (hour, day, month, or year), real weather—such as Indonesia's wet and dry seasons or multi-day cloudy spells—may not follow the statistical independence assumption. Because of this, we do not size systems using textbook confidence intervals or single-cutoff "Good day vs. Bad day" rules, which ignore partial solar charging on overcast days, hide how larger panels reduce battery needs, and miss time-of-day usage effects. Instead, the main pipeline simulates real hourly historical weather directly, while keeping the traditional statistical tests in **Appendix A** for side-by-side comparison.

> **Example site this project was built for:** **Pokmair RT 22 (Terban Village, Yogyakarta, Indonesia)**—a 32-household community water pump.

---

## 2. Required Inputs & Site Configuration

Every run needs **two inputs**:
1. An **hourly sunlight CSV at the location of interest** (for example, `data/Terban_irradiance.csv`: `2014-01-10` to `2024-01-10`, $87,672$ hourly rows / $N = 3,653$ complete days).
2. A **site configuration `.yaml` file** specifying daily electricity demand, roof limit, hardware costs, and plot axes.

### 2.1 Sunlight CSV Columns (`Terban_irradiance.csv` format)
| Header | Type & Unit | Meaning |
| :--- | :--- | :--- |
| `YEAR` | Integer | 4-digit calendar year (local time) |
| `MO` | Integer (`1–12`) | Month of year |
| `DY` | Integer (`1–31`) | Day of month |
| `HR` | Integer (`0–23`) | Hour of day (`0–23`, local time) |
| `ALLSKY_SFC_SW_DWN` | Float ($\text{Wh/m}^2$) | Hourly solar irradiance on a horizontal surface (`-999` means missing) |

### 2.2 Site Configuration File (`configs/<site_id>.yaml`)
All sizing parameters follow `Project Brief.pdf` (Pages 6–7):

```yaml
site:
  id: "terban_rt22"
  name: "Pokmair RT 22, Terban Village, Yogyakarta"
  irradiance_csv: "data/Terban_irradiance.csv"

demand:
  daily_load_wh: 3000.0                # E: Daily energy load from site survey (e.g. 750 W * 4 hrs)
  load_schedule: "daytime_shifted"     # uniform | night_heavy | daytime_shifted | custom
  hourly_weights: null                 # Used only when load_schedule == "custom" (24 weights summing to 1.0)

system_assumptions:                    # From Project Brief.pdf (Pages 6–7)
  efficiency_e_range: [0.70, 0.75, 0.80]  # [low, midpoint, high] overall system efficiency e
  panel_stc_efficiency: 0.16           # Panel efficiency (Area = m / 160 m^2)
  max_roof_area_m2: 12.0               # Available roof area in m^2 (null = no limit)
  system_voltage: 12.0                 # Battery bank voltage V_b (12V or 24V) for Ah reporting

costs:
  pv_cost_per_wp: 5250.0               # Panel cost per Wp (e.g. Rp 5,250/Wp, Table 1)
  battery_cost_per_wh: 2067.0          # Battery cost per Wh (e.g. Rp 2,067/Wh for 12V 200Ah, Table 2)
  grid_tariff_per_kwh: 1444.70         # Local grid rate per kWh for payback calculation

search_grid:
  pv_wp_range: [400, 2000, 100]        # [min_wp, max_wp, step_wp]
  battery_wh_range: [1200, 12000, 600] # [min_wh, max_wh, step_wh]
  target_uptime: 0.99                  # Highlight designs meeting >= 99.0% uptime

weather_validation:
  holdout_years: 3                     # Recent complete years held out for the backtest

pareto:
  x_metric: "capex"                    # Default X-axis metric (Section 5.1)
  y_metric: "uptime_pct"               # Default Y-axis metric (Section 5.1)
  show_uncertainty_band: true          # Shade e = [0.70..0.80] band & overlay worst-year curve
```

---

## 3. Cleaning Raw Weather Data (`ingest.py`)

Before running any weather checks or simulations, `ingest.py` converts the raw CSV into clean hourly and daily tables:

1. **Remove metadata & bad rows:** Skips header lines above `YEAR,MO,DY,HR,ALLSKY_SFC_SW_DWN`, converts `-999` codes to missing values, drops any day with fewer than 24 valid hours, and sorts rows chronologically.
2. **Calculate daily Peak Sun Hours ($S_p$):** Sums each complete day's hourly irradiance and divides by $1,000\text{ W/m}^2$ (per `Project Brief.pdf` p. 6):
   $$S_{p,d} = \frac{1}{1000} \sum_{h=0}^{23} I_{d,h} \quad (\text{kWh/m}^2/\text{day})$$
3. **Flag partial calendar years:** Marks start/end years with fewer than 360 valid days (such as `2014` and `2024` in `Terban_irradiance.csv`) so annual comparisons only use full years, while keeping all complete days for the hourly simulation.
4. **Record data-quality counts:** Logs retained hours, complete days, complete years, and dropped rows for inclusion in `site_report.html`.

---

## 4. Pipeline Flow & 3-Stage Method

```text
[Inputs (Section 2)] ─▶ [Data Cleaning: ingest.py (Section 3)]
                                │
                                ▼
             [Stage 1: Weather Check (validate.py)]
                                │
                                ▼
            [Stage 2: Hourly Simulation (simulate.py)]
                                │
                                ▼
             [Stage 3: Trade-Off Curve (pareto.py)]
                                │
                                ▼
                    [Outputs (Section 7.4)]
```

### Stage 1 — Check Weather Stability (`validate.py`)
Using past sunlight to size a new system assumes recent weather is reasonably consistent. Stage 1 checks this in two ways:
1. **Annual Sunlight & Worst 3-Day Spells:** Plots each complete year's average daily $S_p$ alongside its lowest 3-day rolling sunlight total (shown in `site_report.html`, e.g., `2015–2023` for Terban) to spot long-term drops or worsening cloudy spells.
2. **"Past Predicts Recent" Holdout Test:** Splits complete years into an earlier training window (e.g., `2015–2020`) and a recent holdout window (the last `holdout_years = 3` complete years, e.g., `2021–2023`). It picks the lowest-cost design that reaches `target_uptime` (e.g., $99.0\%$) on the earlier years, then tests that exact design on the unseen recent years:
   * **Pass:** Actual holdout uptime falls within the reported `[e=0.70 .. e=0.80]` / worst-year range.
   * **Weather-Shift Warning:** Actual holdout uptime falls below the conservative bound, warning the user to size to `worst_year_uptime_pct` or the $e = 0.70$ curve instead.

### Stage 2 — Hourly Energy-Balance Simulation (`simulate.py`)
All equations come directly from `Project Brief.pdf` (Pages 6–7):
1. **Solar Generation ($G_t$), Panel Area ($A$), and Battery Size ($B$):**
   $$G_t = m \times \frac{I_t}{1000} \times e, \qquad A = \frac{m}{0.16 \times 1000} = \frac{m}{160}\text{ m}^2, \qquad B = V_b \times c$$
   where $m$ is panel capacity ($\text{Wp}$), $I_t$ is hourly irradiance ($\text{Wh/m}^2$), $e$ is system efficiency, and hourly demand $D_t = E \cdot w_{t \bmod 24}$ follows the site's `load_schedule`.
2. **Hour-by-Hour Battery Level:**
   $$\text{Battery}_t = \text{clip}\!\left(\text{Battery}_{t-1} + G_t - D_t,\; 0,\; B\right)$$
   * Above $B$: the battery is full and extra solar power is logged as wasted sunlight (`curtailment_pct`).
   * Below $0$: the battery is empty and the unmet load is logged as an outage / grid-backup hour.
3. **Performance Ranges for Every Design:** Runs every `(m, B)` pair across all three values in `efficiency_e_range` (`0.70`, `0.75`, `0.80`), recording midpoint results, the efficiency range (`uptime_low_e_pct` to `uptime_high_e_pct`), and the year-to-year weather range (`worst_year_uptime_pct`, `median_year_uptime_pct`, `best_year_uptime_pct`). All results are embedded in `site_report.html`.

### Stage 3 — Trade-Off Curve with Ranges (`pareto.py`)
1. **Apply Limits:** Removes designs that exceed `max_roof_area_m2` (or optional budget/uptime limits passed via CLI flags).
2. **Find Best-Value ("Pareto-Optimal") Designs:** For the chosen `(x_metric, y_metric)` pair (respecting each metric's `minimize` or `maximize` direction), keeps only designs where no valid alternative improves one axis without hurting the other.
3. **Plot Ranges & Milestone Table:** Draws the midpoint ($e = 0.75$) curve with a shaded `e = 0.70..0.80` band and the worst-year curve, plus a milestone summary table (e.g., `95%`, `99%`, `99.5%`, `100%` uptime) listing Cost, PV $\text{Wp}$, Roof $\text{m}^2$, Battery $\text{Wh}/\text{Ah}$, Uptime Range `[e=0.70 .. e=0.80]`, and Worst-Year Uptime.

---

## 5. Customizing the Trade-Off Curve (User Guide)

Because `site_report.html` embeds every metric for every `(PV, Battery)` pair, you can switch plot axes or tighten limits anytime without re-running the simulation.

### 5.1 Built-In Metrics
| Metric Key | Unit | Goal | Meaning |
| :--- | :--- | :--- | :--- |
| `uptime_pct` | `%` | `maximize` | Share of demand hours served at midpoint efficiency ($e = 0.75$) |
| `capex` | Currency (e.g. `Rp`) | `minimize` | Total solar panel + battery cost |
| `worst_year_uptime_pct` | `%` | `maximize` | Uptime % during the cloudiest complete year on record |
| `solar_offset_pct` | `%` | `maximize` | Share of annual $\text{kWh}$ demand supplied by solar |
| `payback_years` | Years | `minimize` | Simple payback period (`capex / annual_grid_savings`) |
| `roof_area_m2` | $\text{m}^2$ | `minimize` | Required panel area ($m / 160\text{ m}^2$) |
| `grid_fallback_kwh_year` | $\text{kWh/yr}$ | `minimize` | Average annual backup energy needed from grid/generator |

### 5.2 Three Ways to Customize Axes & Limits

1. **Edit `configs/<site_id>.yaml` (Saved Default):** Set `x_metric`, `y_metric`, or `max_roof_area_m2` in YAML:
   ```yaml
   pareto:
     x_metric: "roof_area_m2"
     y_metric: "worst_year_uptime_pct"
   ```

2. **Override via CLI Flags (Instant Re-Plot):** Pass `--replot-only` with axis or limit flags (see Section 7.1 for the full flag list) to re-filter the embedded grid data and rebuild `site_report.html` right away:
   ```bash
   # Default: Cost vs. Uptime (with e=[0.70..0.80] & worst-year curves)
   python -m solar_pipeline --config configs/terban_rt22.yaml

   # Instant re-plot: Limit roof area to 8.0 m^2 and plot Roof Area vs. Worst-Year Uptime
   python -m solar_pipeline --config configs/terban_rt22.yaml --x-metric roof_area_m2 --y-metric worst_year_uptime_pct --max-roof-area 8.0 --replot-only

   # Instant re-plot: Cap budget at Rp 11,000,000, require >= 95% uptime, and plot Cost vs. Grid Fallback
   python -m solar_pipeline --config configs/terban_rt22.yaml --x-metric capex --y-metric grid_fallback_kwh_year --max-capex 11000000 --min-uptime 95.0 --replot-only
   ```

3. **Add a New Metric (`pareto.py`):** Add a formula column, label, unit, and direction (`"min"` or `"max"`) to `METRICS_REGISTRY` in `src/solar_pipeline/pareto.py` so it works in YAML configs and CLI flags automatically.

---

## 6. Project Structure, Dependencies & Setup (`solar-statistical-model/`)

### 6.1 Directory Layout
```text
solar-statistical-model/
├── .gitignore                       # Ignores .venv, caches, and generated outputs/
├── QUICKSTART.md                    # WSL setup, CLI reference table & run commands
├── pyproject.toml                   # Package metadata, dependencies, CLI entrypoint
├── data/
│   └── Terban_irradiance.csv        # Hourly irradiance input for Terban
├── configs/
│   ├── terban_rt22.yaml             # Pokmair RT 22 example configuration
│   └── template_site.yaml           # Starter template for any new site
├── reference_data/                  # Pre-study Terban IoT Excel logs (Appendix B)
│   ├── IOT-data-location 5.xlsx
│   └── IOT-data-location 9.xlsx
├── scripts/
│   └── prestudy_iot_validation.py   # Appendix B: Standalone IoT check script
├── src/
│   └── solar_pipeline/
│       ├── __init__.py
│       ├── __main__.py              # Allows `python -m solar_pipeline`
│       ├── config.py                # YAML loader & validation
│       ├── ingest.py                # Section 3: CSV cleaning & daily Sp
│       ├── validate.py              # Stage 1: Weather stability & backtest
│       ├── simulate.py              # Stage 2: Hourly battery simulation
│       ├── pareto.py                # Stage 3: Pareto frontier & METRICS_REGISTRY
│       ├── visualize.py             # Chart generation (embedded into HTML)
│       ├── report.py                # Self-contained clickable HTML report export
│       ├── supplementary.py         # Appendix A: Good/Bad-day statistical suite
│       └── cli.py                   # CLI entrypoint & build_arg_parser()
├── tests/
│   ├── test_config.py               # YAML schema & fingerprint tests
│   ├── test_ingest.py               # Ingestion tests
│   ├── test_validate.py             # Weather validation tests
│   ├── test_simulate.py             # Simulation & range tests
│   ├── test_pareto.py               # Pareto, constraint & CLI tests
│   └── test_supplementary.py        # Appendix A statistical tests
└── outputs/
    ├── prestudy/                    # Appendix B one-off report (iot_prestudy_report.html)
    └── <site_id>/                   # Generated site_report.html (& optional supplementary_report.html)
```

> **Clean Decoupling & Loop Design:** `src/solar_pipeline/` never imports `scripts/`, `reference_data/`, or `openpyxl`—one-off studies (Appendix A and B) live independently and emit standalone HTML reports (`supplementary_report.html` and `iot_prestudy_report.html`). Core pipeline computations are written as readable Python `for` loops with per-stage timing logs (`--verbose`) so accuracy can be audited before optimizing hotspots with NumPy/Numba/SciPy.

> **CLI Note:** `build_arg_parser()` inside `cli.py` uses Python's built-in `argparse` to validate options and apply terminal overrides cleanly before running—keeping CLI parsing separate from simulation code with zero extra packages.

### 6.2 Python Dependencies
* **Python Version:** Python `3.10–3.12` recommended inside a virtual environment (supports `>=3.10, <3.14`).
* Core sizing uses **only pure-Python loops + `matplotlib` + `PyYAML`** (`numpy` and `numba` are intentionally deferred until post-verification optimization). Appendix A and B dependencies live in optional extras so core installs stay minimal.

| Package | Role |
| :--- | :--- |
| `matplotlib` | Plotting climate, Pareto, and battery charts (embedded in HTML) |
| `PyYAML` | Reading site `.yaml` configuration files |
| `scipy` *(optional `supplementary` / `dev`)* | Statistical tests ($t$, $z$, $\chi^2$) for Appendix A |
| `pandas`, `openpyxl` *(optional `prestudy`)* | Reading and cleaning `.xlsx` logs in Appendix B's script |
| `pytest` *(optional `dev`)* | Running automated tests |

#### `pyproject.toml` (Single Source of Truth for Version Bounds)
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
    "matplotlib>=3.8,<4.0",
    "PyYAML>=6.0,<7.0",
]

[project.optional-dependencies]
supplementary = ["scipy>=1.11,<2.0"]
prestudy = ["pandas>=2.1,<3.0", "openpyxl>=3.1,<4.0"]
dev = ["pytest>=8.0", "scipy>=1.11,<2.0"]
all = [
    "pytest>=8.0",
    "scipy>=1.11,<2.0",
    "pandas>=2.1,<3.0",
    "openpyxl>=3.1,<4.0",
]

[project.scripts]
solar-pipeline = "solar_pipeline.cli:main"

[tool.setuptools.packages.find]
where = ["src"]
```

### 6.3 Environment Setup (Bash / WSL)

> **WSL Path Note:** If the project folder is on your Windows drive, open it under `/mnt/c/...` (for example, `cd /mnt/c/Users/neoye/Downloads/solar-statistical-model`). Use `.venv-wsl` to keep WSL separate from any Windows `.venv`, and install `".[all]"` to include tests, Appendix A, and Appendix B (or `".[dev]"` if skipping Appendix B).

#### Option A: Using `uv` (Recommended)
```bash
cd /mnt/c/Users/neoye/Downloads/solar-statistical-model
uv venv .venv-wsl --python 3.11
source .venv-wsl/bin/activate
uv pip install -e ".[all]"
```

#### Option B: Standard `venv` + `pip`
```bash
cd /mnt/c/Users/neoye/Downloads/solar-statistical-model
python3 -m venv .venv-wsl
source .venv-wsl/bin/activate
python -m pip install --upgrade pip
pip install -e ".[all]"
```

---

## 7. Running, Testing & Outputs

### 7.1 Running the Pipeline & CLI Flags
```bash
python -m solar_pipeline --config configs/terban_rt22.yaml --x-metric capex --y-metric uptime_pct --max-roof-area 12.0
```

| CLI Flag | Default | Description |
| :--- | :--- | :--- |
| `--config` | *(required)* | Path to site YAML file (`configs/<site_id>.yaml`) |
| `--x-metric` | From YAML | Override Pareto X-axis metric (Section 5.1) |
| `--y-metric` | From YAML | Override Pareto Y-axis metric (Section 5.1) |
| `--max-roof-area` | From YAML | Override maximum roof area ($\text{m}^2$) |
| `--max-capex` | `none` | Maximum budget cap (local currency) |
| `--min-uptime` | `none` | Minimum `uptime_pct` filter (`0–100`) |
| `--replot-only` | `false` | Re-filter embedded grid data in `outputs/<site_id>/site_report.html`, recompute Pareto frontier, and rebuild the report |
| `--verbose` | `false` | Print detailed QC, backtest, and Pareto logs |

### 7.2 Adding Any New Site (3 Steps)
1. **Save the sunlight CSV** (`YEAR, MO, DY, HR, ALLSKY_SFC_SW_DWN`) inside `data/`.
2. **Copy `configs/template_site.yaml`** to `configs/<new_site>.yaml` and fill in the site's CSV path, daily load, schedule, roof limit, costs, and search grid.
3. **Run `python -m solar_pipeline --config configs/<new_site>.yaml`**, open `outputs/<new_site>/site_report.html` in your browser to explore all charts and analysis, and re-plot with different axes or limits anytime using the flags in Sections 5.2 and 7.1.

### 7.3 Automated Tests (`pytest`)
```bash
pytest -v
```
The test suite checks:
* **`test_config.py`:** Rejects missing sections, invalid `site.id`, bad ranges/metrics, and verifies simulation fingerprinting.
* **`test_ingest.py`:** Handles `-999` / `NaN` / bad dates, tracks duplicate rows, drops incomplete days, flags partial calendar years, and verifies Terban stats ($N = 3,653$ days, mean $S_p = 5.1147\text{ kWh/m}^2/\text{day}$).
* **`test_validate.py`:** Verifies the train/holdout split, consecutive 3-day rolling sunlight checks, and confirms the weather-shift warning triggers on cloudier synthetic holdout years.
* **`test_simulate.py`:** Checks that battery charge stays within $[0, V_b \times c]$, handles floating-point rounding boundaries cleanly, and confirms uptime increases monotonically across $e = [0.70, 0.75, 0.80]$.
* **`test_pareto.py`:** Tests Pareto sorting for all 7 built-in metrics, limit filtering, `build_arg_parser()`, HTML escaping, and `--replot-only` re-plotting.
* **`test_supplementary.py`:** Verifies Appendix A's statistical tests.

### 7.4 Output File (`outputs/<site_id>/`)
The pipeline produces **one self-contained file**—no separate CSVs, JSONs, or PNGs:

| File | Format | Contents |
| :--- | :--- | :--- |
| `site_report.html` | HTML | **Single clickable report** containing all data-quality counts, weather stability & backtest charts, the Pareto trade-off curve (with $e \in [0.70, 0.80]$ and worst-year bands), the cloudiest-year battery trace, clickable section tabs, click-to-zoom charts, collapsible notes, and sortable/clickable design tables (plus embedded grid data for `--replot-only`) |

---

## 8. Key Assumptions & Practical Limits
* **Simple Battery & Loss Model:** Uses one overall efficiency range $e \in [0.70, 0.80]$ and full battery capacity $B = V_b \times c$ from `Project Brief.pdf` (Pages 6–7) so results stay transparent and easy to audit. Local Terban pilot logs are analyzed separately in **Appendix B** strictly to prove the value of daytime load shifting.
* **Flat Horizontal Sunlight Only:** Uses satellite horizontal irradiance (`ALLSKY_SFC_SW_DWN`) without panel tilt modeling because site tilt measurements are not available.
* **Historical Weather Limits:** Stage 1 checks past trends and holdout accuracy, though unprecedented future weather shifts remain possible.
* **Repeatable Daily Load ($E$):** Assumes daily demand matches the site survey; seasonal spikes should be handled by sizing to peak-season demand or using physical storage buffers (such as Terban's water tanks).
* **Grid Steps vs. Real Hardware:** Because the simulation searches fixed panel and battery steps, round the chosen Pareto design to available commercial panel and battery sizes before purchasing (e.g., `Project Brief.pdf` Tables 1–3).

---

## Appendix A — Supplementary Statistical Methods (Optional Comparison)

This standalone module implements the traditional statistical hypothesis tests and binary Good-day vs. Bad-day battery sizing from *FACT Statistical Approaches* and `Project Brief.pdf`. You can run it anytime for comparison without changing the main pipeline's outputs.

### A.1 Running the Comparison Script
```bash
python -m solar_pipeline.supplementary --config configs/terban_rt22.yaml
```
Exports a standalone clickable HTML comparison report into `outputs/<site_id>/`:
* `supplementary_report.html` — Annual trend $t$-test, Bad-day probability, Chi-Squared homogeneity test, Wald-Wolfowitz runs test, naive ($1 - p^{n+1}$) vs. observed Bad-day spell uptime for $n = 0 \dots 6$ backup days, and a beginner-friendly **Glossary & Concepts** tab explaining every term in simple language.

### A.2 Methods & Terban Benchmark Results

1. **Good-Day vs. Bad-Day Cutoff & Naive Probability ($1 - p^{n+1}$):**
   Marks a day as "Bad" ($X_i = 1$) when $S_p < 4.00\text{ kWh/m}^2/\text{day}$ (roughly the bottom $10\%$ of days) and "Good" ($X_i = 0$) otherwise. On Terban ($N = 3,653$ days), $373$ days are Bad ($\hat{p} = 10.21\%$); assuming independent coin-flip days makes a $1$-day backup ($1 - \hat{p}^2$) appear to achieve $98.96\%$ uptime.
2. **Wald-Wolfowitz Runs Test (Do Cloudy Days Cluster?):**
   Counts unbroken streaks ("runs") of Good and Bad days. On Terban, $X = 575$ streaks occur vs. $\mu = 670.83$ expected if days were independent ($|Z| = 8.70 > 1.96$, $p < 0.0001$), proving cloudy days cluster into multi-day spells.
3. **Chi-Squared Homogeneity Test (Do Storm Patterns Shift Across Years?):**
   Splits the record into 2-year blocks and compares counts of Good ($G$), Single Bad ($1B$), and Multi-Day Bad ($\ge 2B$) days. On Terban, $\chi^2 = 33.53 > 15.51$ ($df = 8$, $p < 0.0001$), showing multi-day cloudy spells vary significantly across years (for instance, spiking in `2022–2023`).
4. **Annual Sunlight Trend ($t$-Test):**
   Fits a linear trend across complete calendar years' average daily $S_p$ (`2015–2023` on Terban: slope $-0.0217\text{ kWh/m}^2/\text{day/yr}$, $|t| = 0.70 < 2.36$, $p = 0.509$), finding no statistically significant downward drift in annual average sunlight.
5. **Binary Bad-Day Backup Rule ($V_b \times c \ge (n + 0.5)E$):**
   Uses real consecutive Bad-day spells ($287$ spells on Terban, up to $9$ days long) to find how many backup days $n$ reach $\ge 99\%$ uptime: $n = 1$ day gives $97.65\%$ ($86$ deficit days—fails), while $n = 2$ days ($60$ hours of storage) gives $99.32\%$ ($25$ deficit days—passes).

### A.3 Why the Main Pipeline Uses Hourly Simulation Instead
| Comparison Point | Supplementary Suite (Appendix A) | Main Pipeline (Stages 1–3) | Benefit of Main Pipeline |
| :--- | :--- | :--- | :--- |
| **Overcast charging** | Counts any day below $S_p < 4.0$ as zero solar input | Uses actual hourly sunlight $G_t$ even on cloudy days | Prevents oversized batteries from ignoring partial charging |
| **Panel vs. battery link** | Picks backup days $n$ separately from panel size $m$ | Evaluates `(m, B)` pairs together on a Pareto curve | Shows when bigger panels cut total battery cost |
| **Time of day** | Uses daily totals only | Models hourly demand timing (daytime vs. night) | Shows how daytime loads reduce battery wear and wasted sun |
| **Final output** | Single cutoff or pass/fail test result | Trade-off curve with efficiency & worst-year ranges | Gives clear budget-vs.-reliability options with bounds |

---

## Appendix B — Pre-Study IoT Validation Script (Daytime Load-Shifting Proof)

This standalone script (`scripts/prestudy_iot_validation.py`, taking **no CLI arguments**) checks the fixed Terban IoT Excel logs (`reference_data/IOT-data-location 5.xlsx` and `IOT-data-location 9.xlsx`) and writes `outputs/prestudy/iot_prestudy_report.html` (including a beginner-friendly **Glossary & Concepts** tab). It is kept separate from the main pipeline because new sites rarely have pre-install telemetry, and lighting-only pilot loads ($0.05\text{--}0.16\text{ kWh/day}$) do not transfer to water pumps or other site demands.

### B.1 Reference IoT Files & Cleaning Rules
| File | Site & Installed System (FYI) | Size & Data Notes | Columns Used |
| :--- | :--- | :--- | :--- |
| `IOT-data-location 5.xlsx` | **Location 5 — Aula Masjid Sayap Utara:** Parallel solar system for nightly mosque hall community lighting ($5 \times 10\text{W}$ lights + outdoor lighting + IoT system); $2 \times 100\text{ Wp}$ ($200\text{ Wp}$) PV; $12\text{V } 100\text{Ah}$ ($1,200\text{ Wh}$) LiFePO4 battery | $50,381$ rows ($355$ days) | `timestamp` ($\text{UTC}+7$), `battery_soc`, `pv_current`, `energy_consumed_today` |
| `IOT-data-location 9.xlsx` | **Location 9 — Balai RW:** Solar system for nightly community hall lighting ($3 \times 18\text{W}$ LED lights + IoT system); $2 \times 200\text{ Wp}$ ($400\text{ Wp}$) PV; $12\text{V } 100\text{Ah}$ ($1,200\text{ Wh}$) LiFePO4 battery | $39,858$ valid rows ($1,000$ trailing blank rows; $278$ missing `battery_soc` cells; $283$ days) | `timestamp` ($\text{UTC}+7$), `battery_soc`, `pv_current`, `energy_consumed_today` |

> **Cleaning Rules:** Converts Unix `timestamp` values to local Yogyakarta time ($\text{UTC}+7$), drops trailing blank rows, and skips rows missing `battery_soc` when filtering by state of charge.

### B.2 Single Purpose: Proving the Value of Daytime Load Shifting
* **What it measures:** Prime midday hours (`09:00–15:59` local time) when the battery is already full (`battery_soc >= 99%`) and the charge controller throttles incoming panel current (`pv_current < 0.1 A`).
* **Finding:** Both Location 5 and Location 9 waste **$\approx 48\text{--}50\%$ of prime daytime sunlight** because their LED loads only run at night—directly justifying why `daytime_shifted` pumping (filling overhead water tanks during midday sun) dramatically lowers required battery capacity.

### B.3 Running the Pre-Study Script
```bash
python scripts/prestudy_iot_validation.py
```
