"""Shared pytest fixtures. Fixture HTML is SYNTHETIC: it has the same DOM shape as
the GEARS pages recorded in v3/docs/API-SPEC-2026-10-28.md (D-19..D-23), with fake
values only. Real portal data must never be committed."""
import sys
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parent / "scripts"))

import master_scrape_v3  # noqa: E402


@pytest.fixture
def m():
    return master_scrape_v3


@pytest.fixture
def fixture():
    def read(name: str) -> str:
        return (TESTS / "fixtures" / name).read_text(encoding="utf-8")
    return read
