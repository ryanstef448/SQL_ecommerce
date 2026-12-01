"""Orchestration regression tests (no full dbt build needed)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import duckdb
import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load_pipeline():
    spec = importlib.util.spec_from_file_location("pipeline", ROOT / "pipeline.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_insights_step_works_while_warehouse_is_held_open(monkeypatch):
    """dbt-duckdb keeps an in-process read-write connection open for the life of pipeline.py.
    DuckDB locks the file per process, so the insights step must run in-process; launching it
    as a subprocess fails with 'file is being used by another process'."""
    pipeline = _load_pipeline()
    if not pipeline.WAREHOUSE.exists():
        pytest.skip("warehouse not built; run pipeline.py first")
    calls = []
    monkeypatch.setattr(pipeline.subprocess, "run", lambda *a, **k: calls.append(a) or None)
    held = duckdb.connect(str(pipeline.WAREHOUSE))  # stands in for dbt's open connection
    try:
        ran = []
        pipeline.run_insights(main=lambda: ran.append(duckdb.connect(str(pipeline.WAREHOUSE))
                                                      .execute("select 1").fetchone()))
        assert ran == [(1,)]
        assert calls == [], "insights must not be launched as a subprocess"
    finally:
        held.close()


def test_run_insights_defaults_to_analysis_insights_main():
    pipeline = _load_pipeline()
    mod = pipeline.load_insights_module()
    assert callable(mod.main) and Path(mod.__file__).resolve() == ROOT / "analysis" / "insights.py"
