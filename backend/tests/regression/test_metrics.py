from datetime import datetime

import pytest
from mock_server.data import samples
from mock_server.main import app as mocks


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("Demo-1 2026-12-12 A 班报废 PPM", "= 2000"),
        ("Demo-1 2026-12-12 历史产量", "26520"),
        ("Demo-1 2026-12-12 历史 OEE", "ObservedOee"),
        ("Demo-1 实时UTREL", "80.00%"),
        ("Demo-1 设备", "EQ1"),
        ("Demo-1 线号", "9001"),
        ("Demo-1 班次信息", "teamCode"),
        ("Demo-1 昨天 历史 CT", "CT-9001"),
        ("Demo-1 昨天 实时 CT", "MeasuredAt"),
        ("Demo-1 昨天每小时 CT", "Hour"),
        ("Demo-1 UTabs", "UTabs"),
        ("Demo-1 昨天 MES 测试项", "共 50 条"),
        ("线号9001 昨天工序号700001合格率", "90.00%"),
        ("Demo-1 昨天技术损失", "夹具偏移"),
        ("Demo-1 昨天能源情况", "气能"),
        ("Demo-1 昨天电表", "ScaleFactor"),
        ("Demo-2 昨天用电", "有效桶小计 0"),
        ("查询 DemoEfficiency 的 Schema", "GoalOee"),
    ],
)
def test_intents(ask, question, expected):
    status, text, _ = ask(question)
    assert status == "ok" and expected in text and "模拟数据" in text, text


def test_history_revisions(ask, monkeypatch):
    day = datetime(2026, 12, 12)
    r = [dict(row) for row in samples(day)["DemoReports"][:2]]
    r[1]["AcceptedCount"] = 120
    monkeypatch.setattr("mock_server.main.dates", lambda: [day])
    monkeypatch.setattr("mock_server.main.samples", lambda d: {"DemoReports": r})
    assert "120 件" in ask("Demo-1 2026-12-12 A班产量")[1]


def test_incomplete(ask):
    for name in ("Demo-3", "Demo-2"):
        status, text, _ = ask(name + " 昨天 A班 PPM")
        assert status == "incomplete" and "无法计算" in text
    assert ask("Demo-1 2000-01-01 OEE 趋势图")[::2] == ("empty", [])
    assert ask("Demo-1 昨天A班 OEE")[0] == "invalid_input"
    assert ask("Demo-1 最近8天 每小时产量")[0] == "invalid_input"
    assert ask("Demo-4 昨天用电")[0] == "partial"
    mocks.state.fault = "fallback"
    assert ask("Demo-1 实时OEE")[0] == "ok"
    assert ask("Offline-1 实时OEE")[0] == "error"


def test_followup(ask):
    assert ask("Demo-2 昨天质量异常")[0] == "ok"
    assert ask("谁负责")[0] == "ambiguous"
    assert "模拟责任人" in ask("第2条谁负责")[1]
    assert ask("Demo-1 昨天技术损失")[0] == "ok"
    assert "重新校准" in ask("之前怎么处理")[1]


def test_custom_and_cache(ask, client):
    status, text, _ = ask(
        '/查询 {"query":{"table":"DemoStops","aggregate":"sum","value":"LostDuration","group":["WorkLine"],"order":"Metric","descending":true}}'
    )
    assert status == "ok" and "Metric" in text
    for i in range(2):
        assert "ColumnType" in ask("DemoEfficiency schema")[1]
    with client.app.state.store.tx() as db:
        assert (
            db.execute(
                "SELECT count(*) FROM audit WHERE action='schema' AND source='DemoEfficiency'"
            ).fetchone()[0]
            == 1
        )
