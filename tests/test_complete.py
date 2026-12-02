import pandas as pd
import polars as pl
import pytest

import pytae as pt
from pytae import cli


def _panel_df() -> pt.DataFrame:
    return pt.DataFrame(
        {
            "bank": ["JPM", "JPM", "JPM", "JPM", "Citi", "Citi", "Citi"],
            "quarter": ["2024-Q1", "2024-Q1", "2024-Q2", "2024-Q2", "2024-Q1", "2024-Q1", "2024-Q2"],
            "stage": ["Stage 1", "Stage 2", "Stage 1", "Stage 2", "Stage 1", "Stage 2", "Stage 1"],
            "ecl": [100.0, 40.0, 110.0, None, 80.0, 25.0, 85.0],
        }
    )


def test_complete_observed_values_leaves_null_by_default():
    df = _panel_df()
    out = df.complete("bank", "quarter", "stage")
    assert len(out) == 8  # 2 banks x 2 quarters x 2 stages
    assert list(out.columns) == ["bank", "quarter", "stage", "ecl"]

    pdf = out.to("pandas")
    citi_q2_s2 = pdf[(pdf["bank"] == "Citi") & (pdf["quarter"] == "2024-Q2") & (pdf["stage"] == "Stage 2")]
    assert len(citi_q2_s2) == 1
    assert pd.isna(citi_q2_s2["ecl"].iloc[0])


def test_complete_comma_string_and_fill_preserves_existing_nulls():
    df = _panel_df()
    out = df.complete("bank, quarter, stage", fill={"ecl": 0.0})
    pdf = out.to("pandas")

    # Newly created missing combination (Citi, 2024-Q2, Stage 2) gets filled with 0.0
    citi_q2_s2 = pdf[(pdf["bank"] == "Citi") & (pdf["quarter"] == "2024-Q2") & (pdf["stage"] == "Stage 2")]
    assert citi_q2_s2["ecl"].iloc[0] == 0.0

    # Pre-existing real null (JPM, 2024-Q2, Stage 2) MUST remain null
    jpm_q2_s2 = pdf[(pdf["bank"] == "JPM") & (pdf["quarter"] == "2024-Q2") & (pdf["stage"] == "Stage 2")]
    assert pd.isna(jpm_q2_s2["ecl"].iloc[0])


def test_complete_scalar_fill():
    df = _panel_df()
    out = df.complete("bank", "quarter", "stage", fill=0)
    pdf = out.to("pandas")
    citi_q2_s2 = pdf[(pdf["bank"] == "Citi") & (pdf["quarter"] == "2024-Q2") & (pdf["stage"] == "Stage 2")]
    assert citi_q2_s2["ecl"].iloc[0] == 0.0


def test_complete_explicit_domains_preserve_order_and_borrow_series():
    df = _panel_df()
    # Explicit list adds Stage 3 even though 0 rows have Stage 3 in df
    out = df.complete("bank", "quarter", stage=["Stage 3", "Stage 2", "Stage 1"], fill={"ecl": 0.0})
    assert len(out) == 12  # 2 banks x 2 quarters x 3 stages
    pdf = out.to("pandas")
    jpm_q1 = pdf[(pdf["bank"] == "JPM") & (pdf["quarter"] == "2024-Q1")]
    assert list(jpm_q1["stage"]) == ["Stage 3", "Stage 2", "Stage 1"]
    assert jpm_q1.iloc[0]["ecl"] == 0.0

    # Explicit range & borrowed Series from parent DataFrame
    sub = df.filter("bank == 'Citi'")
    out2 = sub.complete("bank", quarter=df["quarter"], stage=["Stage 1", "Stage 2"], fill={"ecl": 0.0})
    assert len(out2) == 4

    # Numeric range domain
    yr_df = pt.DataFrame({"bank": ["JPM", "JPM"], "year": [2020, 2022], "val": [10, 30]})
    out_yr = yr_df.complete("bank", year=range(2020, 2024), fill={"val": 0})
    assert list(out_yr["year"]) == [2020, 2021, 2022, 2023]
    assert list(out_yr["val"]) == [10, 0, 30, 0]


def test_complete_grouped_by_nested():
    df = pt.DataFrame(
        {
            "country": ["US", "US", "US", "CA", "CA", "CA"],
            "bank": ["JPM", "JPM", "Citi", "RBC", "RBC", "TD"],
            "quarter": ["Q1", "Q2", "Q1", "Q1", "Q3", "Q1"],
            "val": [10, 20, 15, 30, 40, 25],
        }
    )
    out = df.by("country").complete("bank", "quarter", fill={"val": 0})
    pdf = out.to("pandas")
    # US: {JPM, Citi} x {Q1, Q2} = 4 rows; CA: {RBC, TD} x {Q1, Q3} = 4 rows -> 8 total (no cross-country combos)
    assert len(pdf) == 8
    us_rows = pdf[pdf["country"] == "US"]
    assert set(us_rows["bank"]) == {"JPM", "Citi"}
    assert set(us_rows["quarter"]) == {"Q1", "Q2"}
    ca_rows = pdf[pdf["country"] == "CA"]
    assert set(ca_rows["bank"]) == {"RBC", "TD"}
    assert set(ca_rows["quarter"]) == {"Q1", "Q3"}


def test_complete_preserves_duplicate_rows():
    df = pt.DataFrame({"a": ["x", "x", "y"], "b": [1, 1, 2], "v": [10, 20, 30]})
    out = df.complete("a", "b", fill={"v": 0})
    # (x, 1) x 2 + (x, 2) x 1 + (y, 1) x 1 + (y, 2) x 1 = 5 rows
    assert len(out) == 5


def test_complete_accessor_and_top_level():
    pdf = pd.DataFrame({"a": ["x", "y"], "b": [1, 2], "v": [10, 20]})
    out_pd = pdf.pt.complete("a", "b", fill={"v": 0})
    assert len(out_pd) == 4

    pldf = pl.DataFrame({"a": ["x", "y"], "b": [1, 2], "v": [10, 20]})
    out_pl = pldf.pt.complete("a", "b", fill={"v": 0})
    assert len(out_pl) == 4

    out_fn = pt.complete(pdf, "a", "b", fill=0)
    assert len(out_fn) == 4


def test_complete_error_cases():
    df = _panel_df()
    with pytest.raises(ValueError, match="at least one column"):
        df.complete()
    with pytest.raises(KeyError, match="not found"):
        df.complete("nonexistent")
    with pytest.raises(KeyError, match="fill column 'nope' not found"):
        df.complete("bank", "quarter", fill={"nope": 0})
    with pytest.raises(ValueError, match="both positionally and as a domain keyword"):
        df.complete("stage", stage=["Stage 1", "Stage 2"])


def test_cli_complete_and_grouped_complete(tmp_path):
    csv_path = tmp_path / "panel.csv"
    out_csv = tmp_path / "completed.csv"
    pd.DataFrame(
        {
            "country": ["US", "US", "US", "CA", "CA"],
            "bank": ["JPM", "JPM", "Citi", "RBC", "TD"],
            "quarter": ["Q1", "Q2", "Q1", "Q1", "Q3"],
            "val": [10, 20, 15, 30, 25],
        }
    ).to_csv(csv_path, index=False)

    # 1. Explicit domain list + dict fill
    code = cli.main(
        [
            str(csv_path),
            "-complete",
            "bank, quarter=['Q1', 'Q2', 'Q3'], fill={'val': 0}",
            "-o",
            str(out_csv),
        ]
    )
    assert code == 0
    res = pd.read_csv(out_csv)
    assert len(res) == 12  # 4 banks x 3 quarters

    # 2. Grouped completion via -by country -complete
    out_grp = tmp_path / "completed_grp.csv"
    code2 = cli.main(
        [
            str(csv_path),
            "-by",
            "country",
            "-complete",
            "bank, quarter, fill=0",
            "-o",
            str(out_grp),
        ]
    )
    assert code2 == 0
    res2 = pd.read_csv(out_grp)
    assert len(res2) == 8  # US: 2x2=4, CA: 2x2=4
