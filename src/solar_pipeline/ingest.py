"""Stage 0 (Data Prep): Clean hourly irradiance CSVs and aggregate daily Peak Sun Hours."""

from __future__ import annotations

import csv
import datetime
import math
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class DailyRecord:
    date_str: str
    year: int
    month: int
    day: int
    sp_kwh_m2: float
    is_complete_year: bool


@dataclass(frozen=True)
class IngestResult:
    years: list[int]
    months: list[int]
    days: list[int]
    hours: list[int]
    irradiance_wh_m2: list[float]
    daily_records: list[DailyRecord]
    complete_years: list[int]
    partial_years: list[int]
    qc_summary: dict[str, Any]


def load_irradiance_csv(
    csv_path: str | Path,
    min_days_complete_year: int = 360,
) -> IngestResult:
    """Parse NASA/POWER-style irradiance CSV using explicit readable Python loops.

    Steps:
    1. Skip header lines until `YEAR,MO,DY,HR,ALLSKY_SFC_SW_DWN`.
    2. Treat `-999`, non-finite values, and invalid calendar dates as missing.
    3. Keep only complete days containing all 24 valid hours (0..23), sorted chronologically.
    4. Compute daily Peak Sun Hours Sp = sum(I_h) / 1000.0.
    5. Flag partial start/end calendar years (< 360 complete days).
    """
    path = Path(csv_path)
    if not path.exists():
        raise FileNotFoundError(f"Irradiance CSV not found: {path}")

    raw_rows = 0
    missing_rows = 0
    duplicate_rows = 0
    by_day: dict[tuple[int, int, int], dict[int, float]] = defaultdict(dict)

    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        header_found = False
        for line in handle:
            if line.strip().upper().startswith("YEAR,MO,DY,HR,ALLSKY_SFC_SW_DWN"):
                header_found = True
                break

        if not header_found:
            raise ValueError(
                f"Expected header 'YEAR,MO,DY,HR,ALLSKY_SFC_SW_DWN' not found in {path}"
            )

        reader = csv.reader(handle)
        for row in reader:
            if not row or len(row) < 5:
                continue
            raw_rows += 1
            try:
                year = int(row[0].strip())
                month = int(row[1].strip())
                day = int(row[2].strip())
                hour = int(row[3].strip())
                irr = float(row[4].strip())
                datetime.date(year, month, day)
            except ValueError:
                missing_rows += 1
                continue

            if not math.isfinite(irr) or irr <= -900.0 or hour < 0 or hour > 23:
                missing_rows += 1
                continue

            # Clamp minor negative sensor noise to zero while preserving valid daylight
            if irr < 0.0:
                irr = 0.0

            date_key = (year, month, day)
            if hour in by_day[date_key]:
                duplicate_rows += 1
            by_day[date_key][hour] = irr

    sorted_dates = sorted(by_day.keys())
    complete_day_keys: list[tuple[int, int, int]] = []
    dropped_incomplete_days = 0
    days_per_year: dict[int, int] = defaultdict(int)

    for date_key in sorted_dates:
        hour_map = by_day[date_key]
        if len(hour_map) == 24:
            complete_day_keys.append(date_key)
            days_per_year[date_key[0]] += 1
        else:
            dropped_incomplete_days += 1

    if not complete_day_keys:
        raise ValueError(
            f"No complete 24-hour days remained after cleaning {path} "
            f"(raw_rows={raw_rows}, missing_rows={missing_rows})."
        )

    complete_years = sorted(
        yr for yr, cnt in days_per_year.items() if cnt >= min_days_complete_year
    )
    partial_years = sorted(
        yr for yr, cnt in days_per_year.items() if cnt < min_days_complete_year
    )
    complete_year_set = set(complete_years)

    years_out: list[int] = []
    months_out: list[int] = []
    days_out: list[int] = []
    hours_out: list[int] = []
    irr_out: list[float] = []
    daily_records: list[DailyRecord] = []
    sp_sum = 0.0

    for year, month, day in complete_day_keys:
        hour_map = by_day[(year, month, day)]
        day_irr_sum = 0.0
        for hour in range(24):
            val = hour_map[hour]
            years_out.append(year)
            months_out.append(month)
            days_out.append(day)
            hours_out.append(hour)
            irr_out.append(val)
            day_irr_sum += val

        sp_val = day_irr_sum / 1000.0
        sp_sum += sp_val
        daily_records.append(
            DailyRecord(
                date_str=f"{year:04d}-{month:02d}-{day:02d}",
                year=year,
                month=month,
                day=day,
                sp_kwh_m2=sp_val,
                is_complete_year=(year in complete_year_set),
            )
        )

    n_days = len(daily_records)
    mean_sp = sp_sum / n_days

    qc_summary: dict[str, Any] = {
        "source_file": str(path),
        "raw_rows": raw_rows,
        "missing_rows": missing_rows,
        "duplicate_rows": duplicate_rows,
        "dropped_incomplete_days": dropped_incomplete_days,
        "retained_hours": len(irr_out),
        "complete_days": n_days,
        "complete_years": complete_years,
        "partial_years": partial_years,
        "date_start": daily_records[0].date_str,
        "date_end": daily_records[-1].date_str,
        "mean_sp_kwh_m2_day": round(mean_sp, 4),
    }

    return IngestResult(
        years=years_out,
        months=months_out,
        days=days_out,
        hours=hours_out,
        irradiance_wh_m2=irr_out,
        daily_records=daily_records,
        complete_years=complete_years,
        partial_years=partial_years,
        qc_summary=qc_summary,
    )
