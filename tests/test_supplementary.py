"""Tests for Appendix A supplementary statistical tests (supplementary.py)."""

import datetime
from pathlib import Path

import pytest

from solar_pipeline.ingest import DailyRecord, IngestResult, load_irradiance_csv
from solar_pipeline.supplementary import (
    build_arg_parser,
    compute_supplementary_analysis,
    write_supplementary_html,
)


def test_supplementary_clustered_spells_and_html(tmp_path: Path) -> None:
    # Construct 4 years (2 two-year blocks) with clustered 3-day and 5-day Bad spells
    daily: list[DailyRecord] = []
    for yr in (2018, 2019, 2020, 2021):
        start_date = datetime.date(yr, 1, 1)
        for offset in range(120):
            cur = start_date + datetime.timedelta(days=offset)
            d = offset + 1
            sp = 2.0 if (10 <= d <= 12 or (yr >= 2020 and 50 <= d <= 54)) else 6.0
            daily.append(DailyRecord(cur.isoformat(), cur.year, cur.month, cur.day, sp, True))

    ingest = IngestResult([], [], [], [], [], daily, [2018, 2019, 2020, 2021], [], {})
    res = compute_supplementary_analysis(ingest, daily_load_wh=3000.0, bad_day_threshold=4.0)

    assert res["runs_test"]["clustered"] is True
    assert res["spells_summary"]["max_spell_days"] == 5
    out_html = write_supplementary_html(tmp_path / "supp.html", "Test Site", res)
    assert out_html.exists()
    html_text = out_html.read_text(encoding="utf-8")
    assert "Wald-Wolfowitz Run Test" in html_text
    assert "Glossary (Beginner Guide)" in html_text
    assert "r&sup2;" in html_text
    assert ".pdf" not in html_text.lower()

    parser = build_arg_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["--config", "a.yaml", "--output-dir", "out"])


def test_supplementary_terban_benchmarks() -> None:
    terban = Path("data/Terban_irradiance.csv")
    if not terban.exists():
        pytest.skip("data/Terban_irradiance.csv not present")

    ingest = load_irradiance_csv(terban)
    res = compute_supplementary_analysis(ingest, daily_load_wh=3000.0, bad_day_threshold=4.0)

    assert res["n_days"] == 3653
    assert res["n_bad_days"] == 373
    assert res["runs_test"]["observed_runs"] == 575
    assert res["runs_test"]["clustered"] is True
    assert res["chi_squared"]["df"] == 8
    assert res["chi_squared"]["non_homogeneous"] is True
    assert res["annual_trend"]["significant"] is False
    assert res["spells_summary"]["total_spells"] == 287
    assert res["spells_summary"]["max_spell_days"] == 9
