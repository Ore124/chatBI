import json
from io import BytesIO

import pytest
from mock_server.main import app as mocks
from openpyxl import load_workbook
from PIL import Image


def download(client, a, uid="a", chat="main"):
    return client.get(
        "/api/v1/artifacts/" + a["id"], params={"chat_id": chat}, headers={"X-ChatBI-User": uid}
    )


def test_trace_and_access(client, ask):
    status, text, files = ask("DMC-001 昨天导出Excel")
    assert status == "ok" and "关联 10 个产品" in text
    a = files[0]
    assert download(client, a, "b").status_code == 404
    assert download(client, a, chat="different").status_code == 404
    book = load_workbook(BytesIO(download(client, a).content))
    sheet = book.active
    it = sheet.values
    keys = next(it)
    rows = [dict(zip(keys, r)) for r in it]
    assert len(rows) == 50 and "模拟" in sheet.title
    items = [r for r in rows if r["SourceTable"] == "DemoReadings"]
    assert len(items) == 20 and all(r["Result"] is None for r in items)
    assert rows[0]["MeasuredAt"].endswith("08:00:00")
    assert "Pressure" in ask("Excel 有哪些测试项")[1]
    assert ask("Excel 有哪些测试项", uid="b")[0] == "invalid_input"
    assert ask("DMC-001 昨天导出Excel", role="viewer")[0] == "denied"


@pytest.mark.parametrize(("fault", "expected"), [("truncate", "incomplete"), ("limit", "over_limit")])
def test_no_partial_workbook(ask, client, fault, expected):
    mocks.state.fault = fault
    assert ask("Demo-1 昨天导出 MES 测试项")[::2] == (expected, [])
    assert not list(client.app.state.store.root.glob("*.xlsx"))


def test_confirmation(ask, client):
    assert ask("Demo-1 昨天 DemoMeasurements 预览")[0] == "ok"
    s, text, _ = ask("申请接口")
    assert s == "ok" and "declare query_parameters" in text and "Demo-1" not in text
    store = client.app.state.store
    with store.tx() as db:
        assert not db.execute("select * from submissions").fetchall()
    assert ask("确认申请", uid="b")[0] != "ok"
    assert ask("确认申请", chat="two")[0] != "ok"
    assert ask("确认申请")[0] == "ok"
    assert ask("确认申请")[0] == "denied"
    with store.tx() as db:
        assert db.execute("select status from submissions").fetchall() == [("submitted",)]
    ask("申请接口")
    ask("Demo-1 昨天测试项")
    assert ask("确认申请")[0] != "ok"
    assert ask("申请接口")[0] != "ok"


def test_charts(ask, client):
    for question in ["Demo-2 昨天每小时产量趋势", "昨天用电排行", "Demo-1 昨天停机损失帕累托图"]:
        a = ask(question)[2][0]
        html = download(client, a).text
        assert len(html) < 100000 and "plotly-3.1.0.min.js" in html and "cdn.plot.ly" not in html
        if "产量" in question:
            data = json.loads(html.split('type="application/json">')[1].split("</script>")[0])
            assert len(data["hourly"]) == 24 and len(data["gaps"]) == 5
            assert data["series"][0]["y"][9] is None
    gif = ask("Demo-1 最近7天 OEE GIF")[2][0]
    assert Image.open(BytesIO(download(client, gif).content)).n_frames == 7


def test_statistics(ask, client):
    ask("DMC-001 昨天导出Excel")
    for chart in ["趋势", "Force 子图", "Force 散点", "直方图", "箱线图", "SPC"]:
        status, text, files = ask("Excel Pressure " + chart)
        assert status == "ok", text
        assert download(client, files[0]).content.startswith(b"\x89PNG")
        if chart == "SPC":
            assert "UCL" in text
        if chart == "Force 散点":
            assert "SerialKey+RunKey" in text


def test_transactions(client, ask):
    store = client.app.state.store
    with store.session(("a", "main")):
        assert ask("Demo-1 昨天产量")[0] == "busy"
        assert ask("Demo-1 昨天产量", uid="b")[0] == "ok"
        assert ask("Demo-1 昨天产量", chat="other")[0] == "ok"
    assert (
        client.get("/api/v1/artifacts/a?chat_id=x", headers={"Authorization": "Bearer wrong"}).status_code
        == 401
    )
    with store.tx() as db:
        assert client.app.state.cfg.pipe_secret.get_secret_value() not in str(
            db.execute("SELECT * FROM audit").fetchall()
        )


def test_retests_and_invalid_measurements(ask):
    assert ask("DMC-9003 昨天导出Excel")[0] == "ok"
    assert ask("Excel Pressure Force 散点图")[0] == "ambiguous"
    assert ask("Excel Pressure Force 散点图 最新一次")[0] == "ok"
    assert '"Speed": 1' in ask("Excel Speed 直方图")[1]


def test_aggregate_integrity(ask):
    mocks.state.fault = "truncate"
    assert ask("Demo-1 昨天用电趋势")[::2] == ("incomplete", [])
    assert ask("Demo-1 昨天导出历史产量")[::2] == ("incomplete", [])


def test_concurrent_portal_users(ask):
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda uid: ask("Demo-1 昨天 A班 PPM", uid=uid), ["u1", "u2", "u3", "u4"]))
    assert all(s == "ok" and "= 2000" in text for s, text, _ in results)


def test_shift_replay(ask):
    assert ask("Demo-1 A班 PPM")[0] == "clarify"
    assert ask("Demo-1 当前班次 PPM")[0] == "ok"
    assert ask("导出 Excel")[0] == "ok"
    assert ask("Demo-1 昨天 A班 每小时产量")[0] == "ok"
    assert ask("导出 Excel")[0] == "ok"
    assert ask("Demo-1 线号9002 昨天 A班 PPM")[0] == "ambiguous"
    assert "26520" in ask("Demo-1 2026-12-12 产量")[1]
    assert ask("2000-01-01 呢")[0] == "empty"
