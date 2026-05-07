from pathlib import Path

import pytest


@pytest.mark.parametrize(
    "name,expected",
    [
        ("orders_2026-05-05.csv", "orders"),
        ("sales-q1.parquet", "sales_q1"),
        ("people.csv", "people"),
        ("999bad.json", "t_999bad"),
        ("multi__name.csv", "multi__name"),
        ("Daily_Report_2026-01-15.tsv", "daily_report"),
    ],
)
def test_filename_to_table(name, expected):
    from csv_ingest_mcp.watcher import _filename_to_table

    assert _filename_to_table(Path(name)) == expected


def test_filename_to_table_punctuation_fallback():
    from csv_ingest_mcp.watcher import _filename_to_table

    out = _filename_to_table(Path("---.csv"))
    assert out and (out[0].isalpha() or out[0] == "_")
