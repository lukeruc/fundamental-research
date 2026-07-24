"""conftest.py —— 年报切分测试共享 fixtures。"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

TOOLS_DIR = Path(__file__).resolve().parents[1]


def _load_module(name: str, file_path: Path):
    spec = importlib.util.spec_from_file_location(name, file_path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="session")
def splitter():
    return _load_module("year_report_splitter", TOOLS_DIR / "year_report_splitter.py")


@pytest.fixture(scope="session")
def patterns():
    return _load_module("section_patterns", TOOLS_DIR / "section_patterns.py")


@pytest.fixture(scope="session")
def year_report_dir():
    d = Path("/home/luke/projects/investment/data/fundamental/year-report")
    if not d.exists():
        pytest.skip(f"year-report 目录不存在: {d}")
    return d


@pytest.fixture(scope="session")
def all_samples(year_report_dir):
    return sorted(year_report_dir.glob("*.txt"))


@pytest.fixture(scope="session")
def non_financial_samples(all_samples):
    """非金融样本(由测试本身做金融业识别后过滤)。"""
    return all_samples
