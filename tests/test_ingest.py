"""Tests for Stage 0 irradiance ingestion (ingest.py)."""

from pathlib import Path

import pytest

from solar_pipeline.ingest import load_irradiance_csv


def test_ingest_handles_missing_and_incomplete_days(tmp_path: Path) -> None:
    csv_file = tmp_path / "sample.csv"
    lines = [
        "-BEGIN HEADER-",
        "Mock solar file",
        "-END HEADER-",
        "YEAR,MO,DY,HR,ALLSKY_SFC_SW_DWN",
    ]
    # Day 1: complete 24 hours (total = 5,000 Wh/m^2 -> Sp = 5.0)
    for hr in range(24):
        val = 500.0 if 7 <= hr <= 16 else 0.0
        lines.append(f"2020,1,2,{hr},{val}")
    # Day 2: missing hour 12 (-999) -> should be dropped as incomplete
    for hr in range(24):
        val = -999.0 if hr == 12 else 100.0
        lines.append(f"2020,1,1,{hr},{val}")

    csv_file.write_text("\n".join(lines), encoding="utf-8")
    res = load_irradiance_csv(csv_file, min_days_complete_year=1)

    assert res.qc_summary["missing_rows"] == 1
    assert res.qc_summary["dropped_incomplete_days"] == 1
    assert res.qc_summary["complete_days"] == 1
    assert res.qc_summary["retained_hours"] == 24
    assert res.daily_records[0].date_str == "2020-01-02"
    assert res.daily_records[0].sp_kwh_m2 == pytest.approx(5.0)
    assert res.complete_years == [2020]


def test_ingest_rejects_nan_bad_dates_and_tracks_duplicates(tmp_path: Path) -> None:
    csv_file = tmp_path / "edge.csv"
    lines = ["YEAR,MO,DY,HR,ALLSKY_SFC_SW_DWN"]
    # Invalid calendar date (Feb 30) -> counted as missing_rows
    lines.append("2020,2,30,12,500.0")
    # NaN irradiance -> counted as missing_rows
    lines.append("2020,1,1,12,nan")
    # Complete day 2020-01-03 with one duplicate hour (hr=10)
    for hr in range(24):
        lines.append(f"2020,1,3,{hr},100.0")
    lines.append("2020,1,3,10,300.0")

    csv_file.write_text("\n".join(lines), encoding="utf-8")
    res = load_irradiance_csv(csv_file, min_days_complete_year=1)

    assert res.qc_summary["missing_rows"] == 2
    assert res.qc_summary["duplicate_rows"] == 1
    assert res.qc_summary["complete_days"] == 1
    # Hour 10 updated from 100 -> 300 (+200 Wh -> 2.4 + 0.2 = 2.6 kWh/m^2)
    assert res.daily_records[0].sp_kwh_m2 == pytest.approx(2.6)


def test_ingest_raises_on_zero_complete_days(tmp_path: Path) -> None:
    csv_file = tmp_path / "empty.csv"
    csv_file.write_text("YEAR,MO,DY,HR,ALLSKY_SFC_SW_DWN\n2020,1,1,0,-999\n", encoding="utf-8")
    with pytest.raises(ValueError, match="No complete 24-hour days"):
        load_irradiance_csv(csv_file)


def test_ingest_terban_real_dataset() -> None:
    terban = Path("data/Terban_irradiance.csv")
    if not terban.exists():
        pytest.skip("data/Terban_irradiance.csv not present")

    res = load_irradiance_csv(terban)
    assert res.qc_summary["complete_days"] == 3653
    assert res.qc_summary["retained_hours"] == 87672
    assert res.qc_summary["mean_sp_kwh_m2_day"] == pytest.approx(5.1147, abs=1e-4)
    assert res.complete_years == list(range(2015, 2024))
    assert res.partial_years == [2014, 2024]
