from __future__ import annotations

from pathlib import Path

import pytest

from risk_inspection.config import AppConfig, load_config

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def config() -> AppConfig:
    return load_config(ROOT / "config" / "rules.json")


@pytest.fixture
def config_path() -> Path:
    return ROOT / "config" / "rules.json"
