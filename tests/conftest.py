import os
from pathlib import Path

import pandas as pd
import pytest


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    d = tmp_path / "data"
    d.mkdir()
    return d


@pytest.fixture
def sample_csv(data_dir: Path) -> Path:
    p = data_dir / "sample.csv"
    pd.DataFrame(
        [
            {"id": 1, "name": "Alice", "created_at": "2026-05-05"},
            {"id": 2, "name": "Bob", "created_at": "2026-05-04"},
            {"id": 3, "name": "Carol", "created_at": "2026-05-03"},
        ]
    ).to_csv(p, index=False)
    return p


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch, data_dir: Path, tmp_path: Path) -> Path:
    db_file = tmp_path / "test.db"
    monkeypatch.setenv("CSV_MCP_ALLOWED_DIRS", str(data_dir))
    monkeypatch.setenv("CSV_MCP_DB_URL", f"sqlite:///{db_file}")
    return db_file
