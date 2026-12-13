# Solar PV & Battery Sizing Pipeline (`solar-stat-model`)

A reusable solar PV and battery sizing tool originally built for a **32-household community water pump in Pokmair RT 22, Terban Village, Yogyakarta, Indonesia**.

Instead of relying on single-number "average day" rules, the pipeline tests hundreds of solar panel (`Wp`) and battery (`Wh`) combinations hour by hour in a multi-year sunlight simulator built from historical satellite weather records. It then plots range-based Pareto trade-off curves so decision makers can compare cost, uptime, and worst-year reliability across realistic sunlight and efficiency conditions.

---

## Key Features

- **Single Clickable HTML Report:** Outputs one self-contained report (`outputs/<site_id>/site_report.html` — no separate CSV, JSON, or PNG files) featuring 5 interactive tabs, click-to-zoom charts, sortable/clickable design tables, and a live Design Explorer.
- **Historical Weather Backtest:** Runs a chronological *"Past Predicts Recent"* holdout check to verify whether historical weather records reliably predict recent years before sizing hardware.
- **Customizable 7-Metric Pareto Frontier:** Trade off any pair of `capex`, `uptime_pct`, `worst_year_uptime_pct`, `solar_offset_pct`, `payback_years`, `roof_area_m2`, and `grid_fallback_kwh_year`, with instant `--replot-only` re-filtering and axis swapping from the embedded HTML data.
- **Readable Pure-Python Core:** Core simulation loops are written in straightforward Python `for` loops so every calculation is easy to read, verify, and profile.
- **Decoupled One-Off Studies:** Optional statistical comparison (**Appendix A**) and IoT daytime load-shifting validation (**Appendix B**) live outside the repeatable core pipeline and generate their own standalone HTML reports.

---

## Project Layout

```text
solar-statistical-model/
├── configs/
│   ├── terban_rt22.yaml                  # Built-in Terban RT 22 community water pump config
│   └── template_site.yaml                # Starter config template for new sites
├── data/
│   └── Terban_irradiance.csv             # Hourly NASA POWER irradiance records (2014–2024)
├── reference_data/
│   ├── IOT-data-location 5.xlsx          # Terban IoT log (Location 5: Aula Masjid Sayap Utara)
│   └── IOT-data-location 9.xlsx          # Terban IoT log (Location 9: Balai RW)
├── scripts/
│   └── prestudy_iot_validation.py        # Appendix B: one-off IoT daytime load-shifting check
├── src/solar_pipeline/
│   ├── __init__.py
│   ├── __main__.py                       # Enables `python -m solar_pipeline`
│   ├── cli.py                            # CLI entrypoint and workflow runner
│   ├── config.py                         # YAML loading, validation, and config fingerprinting
│   ├── ingest.py                         # Hourly CSV cleaning, QC, and daily Sp aggregation
│   ├── validate.py                       # Annual weather stats and holdout backtest
│   ├── simulate.py                       # Hourly PV + battery dispatch grid simulator
│   ├── pareto.py                         # Feasible filtering, Pareto frontier, and target selection
│   ├── visualize.py                      # In-memory Matplotlib chart rendering
│   ├── report.py                         # Self-contained HTML generator and JSON cache reader
│   └── supplementary.py                  # Appendix A: traditional statistical comparison suite
├── tests/                                # Automated unit and integration tests (pytest)
├── outputs/                              # Generated HTML reports (gitignored)
├── pyproject.toml                         # Package metadata and dependencies
├── README.md                              # Project overview, layout, and quick start
├── QUICKSTART.md                          # Full CLI flag reference, WSL workflow & one-off commands
└── solar_statistical_modeling_workflow.md # Detailed methodology, formulas, and assumptions
```

**Requirements:** Python `>=3.10,<3.14`. The repeatable core pipeline in `src/solar_pipeline/` only requires **`matplotlib`** and **`PyYAML`**. Optional extras in `pyproject.toml` support standalone studies and testing: `supplementary` (`scipy`), `prestudy` (`pandas`, `openpyxl`), `dev` (`pytest`, `scipy`), and `all`.

---

## Quick Start (WSL / Bash)

Run commands inside a **WSL (Ubuntu/Bash)** terminal with an isolated virtual environment (`.venv-wsl`):

```bash
cd /mnt/c/Users/neoye/Downloads/solar-statistical-model

# One-time setup
uv venv .venv-wsl --python 3.11
source .venv-wsl/bin/activate
uv pip install -e ".[all]"

# Run tests
pytest -v

# Run the sizing pipeline on Terban RT 22
python -m solar_pipeline --config configs/terban_rt22.yaml --verbose

# Open the clickable HTML report from WSL
explorer.exe outputs/terban_rt22/site_report.html
```

See [QUICKSTART.md](QUICKSTART.md) for standard `venv`/`pip` setup, the full CLI argument reference table, instant `--replot-only` examples, and commands for running Appendix A and Appendix B.

---

## Built-In Example Results (Terban RT 22)

Running `configs/terban_rt22.yaml` (`3,000 Wh/day` water pump load, `daytime_shifted` schedule, `12.0 m²` max roof area, `>=99.0%` target uptime) produces:

- **Weather Dataset (`2014-01-10` to `2024-01-10`):** `3,653` complete 24-hour days, mean Peak Sun Hours `Sp = 5.1147 kWh/m²/day`.
- **Weather Holdout Backtest (`2015–2020` → `2021–2023`):** **Pass** (`99.43%` actual holdout uptime vs. `98.90%` conservative lower bound).
- **Recommended Target Design (`>=99.0%` uptime):**
  - **Solar Array:** `1,100 Wp`
  - **Battery Bank:** `1,800 Wh` (`150 Ah` @ `12V`)
  - **Estimated CAPEX:** `Rp 9,495,600`
  - **Uptime Range (`e = [0.70, 0.75, 0.80]`):** `99.44%` midpoint (`98.93%–99.66%`), worst-year uptime `98.90%`
  - **Estimated Simple Payback:** `6.01 years`

---

## Running for a New Site

1. Place your site's hourly irradiance CSV (`YEAR,MO,DY,HR,ALLSKY_SFC_SW_DWN`) inside `data/`.
2. Copy [`configs/template_site.yaml`](configs/template_site.yaml) to `configs/<site_id>.yaml` and update the site metadata, daily energy demand (`daily_load_wh`), `load_schedule`, unit costs, and search grid.
3. Run `python -m solar_pipeline --config configs/<site_id>.yaml --verbose` and open `outputs/<site_id>/site_report.html`.

---

## Documentation

- [QUICKSTART.md](QUICKSTART.md) — WSL setup, complete CLI argument reference tables, `--replot-only` usage, and Appendix A/B commands.
- [solar_statistical_modeling_workflow.md](solar_statistical_modeling_workflow.md) — Full project specification, simulation math, statistical background, and Terban case-study assumptions.
