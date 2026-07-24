"""sessions 工具测试。"""

from __future__ import annotations

from pathlib import Path


def test_session_create_initializes_db(tools, tmp_path):
    result = tools["session_create"](
        workspace_path=str(tmp_path), name="测试案件", goal="基本面研究", depth_limit=3
    )
    assert "case_path" in result
    assert (Path(result["case_path"]) / "case.db").exists()
    assert result["depth_limit"] == 3


def test_session_get_returns_active(tools, fresh_case_with_session):
    result = tools["session_get"]()
    assert result["goal"] == "test goal"
    assert result["depth_limit"] == 3


def test_session_get_without_active_returns_error(tools):
    result = tools["session_get"]()
    assert result["error"] == "no_active_db"


def test_session_open_existing(tools, tmp_path):
    create = tools["session_create"](
        workspace_path=str(tmp_path), name="x", goal="g"
    )
    # 清掉再开
    from investigation_graph.db import clear_active_case
    clear_active_case()
    opened = tools["session_open"](case_path=create["case_path"])
    assert opened["goal"] == "g"


def test_session_open_missing_db(tools, tmp_path):
    result = tools["session_open"](case_path=str(tmp_path / "nope"))
    assert result["error"] == "case_not_found"
