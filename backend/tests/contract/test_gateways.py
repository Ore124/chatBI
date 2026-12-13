import asyncio
import json

import httpx
import pytest
from backend.app.adapters.client import Gateway
from backend.app.agent.planner import plan
from backend.app.core.config import Problem, Settings
from backend.app.domain.interface_application.service import draft
from backend.app.query.compiler import Filter, Query
from backend.app.query.service import details
from openwebui.chatbi_pipe import Pipe


def config(**kwargs):
    return Settings(_env_file=None, pipe_secret="x" * 32, **kwargs)


def test_relogin_and_truncated_export():
    attempts = []

    def respond(request):
        attempts.append(request.url.path)
        if request.url.path == "/demo/session":
            return httpx.Response(200, headers={"x-demo-session": "temporary"})
        if len(attempts) == 2:
            return httpx.Response(401)
        assert request.headers["x-demo-session"] == "temporary"
        body = json.loads(request.content)
        kql = body["kql"]
        assert kql.startswith('DemoEfficiency | where WorkLine == "Demo-1"')
        data = [{"Total": 1000}] if kql.endswith("Total=count()") else [{}] * 999
        return httpx.Response(200, json={"data": data, "message": "success"})

    async def scenario():
        gw = Gateway(config(), httpx.MockTransport(respond))
        async with gw.http:
            with pytest.raises(Problem, match="999") as err:
                await details(
                    gw,
                    [Query(table="DemoEfficiency", filters=[Filter(field="WorkLine", value="Demo-1")])],
                    excel=True,
                )
            assert err.value.code == "incomplete"
        assert attempts.count("/demo/session") == 2

    asyncio.run(scenario())


def test_live_wire_and_no_write(tmp_path):
    from backend.app.core.config import BASE

    cfg = config(
        data_mode="live",
        warehouse_user="fixture",
        warehouse_password="test",
        catalog_account="test",
        routes_file=str(BASE / "config/routes/mock.yaml"),
        portal_url="http://portal.test",
    )

    def handler(r):
        if r.url.path == "/demo/session":
            assert json.loads(r.content) == {"username": "fixture", "password": "test"}
            return httpx.Response(200, headers={"x-demo-session": "temp"})
        assert json.loads(r.content) == {
            "kql": "DemoStops | summarize Metric=sum(LostDuration) by WorkLine"
        }
        return httpx.Response(200, json={"data": [{"Metric": 10, "WorkLine": "A"}]})

    async def scenario():
        gw = Gateway(cfg, httpx.MockTransport(handler))
        async with gw.http:
            assert (
                await gw.execute(
                    Query(
                        table="DemoStops",
                        aggregate="sum",
                        value="LostDuration",
                        group=["WorkLine"],
                    )
                )
            )[0]["Metric"] == 10
            with pytest.raises(Problem, match="关闭"):
                await gw.warehouse("apply", {})

    asyncio.run(scenario())


def test_unregistered_response_columns_are_blocked():
    def respond(r):
        if r.url.path == "/demo/session":
            return httpx.Response(200, headers={"x-demo-session": "temp"})
        kql = json.loads(r.content)["kql"]
        assert " | project " in kql and "ObservedOee" in kql
        return httpx.Response(200, json={"data": [{"ObservedOee": 81, "NewColumn": 123}]})

    async def scenario():
        gw = Gateway(config(), httpx.MockTransport(respond))
        async with gw.http:
            with pytest.raises(Problem, match="返回列"):
                await gw.execute(Query(table="DemoEfficiency"))

    asyncio.run(scenario())


def test_catalog_and_host_failover():
    calls = []

    def respond(r):
        calls.append(r.url.host)
        if r.url.host == "catalog.test":
            assert json.loads(r.content)["criteria"] == [
                {"operator": "", "comparison": "=", "field": "DisplayLine", "term": "Demo-1"}
            ]
            return httpx.Response(200, json={"data": [{"DisplayLine": "Demo-1", "LineNumber": "9001"}]})
        if r.url.host == "primary.test":
            raise httpx.ReadTimeout("test")
        assert dict(r.url.params) == {"lineKey": "000000009001", "sampleAt": "2026-12-12T12:00:00"}
        return httpx.Response(200, json={"actual": 800, "baseline": 1000})

    async def scenario():
        gw = Gateway(config(), httpx.MockTransport(respond))
        async with gw.http:
            no = (await gw.catalog("lines", "DisplayLine", "Demo-1", 1, 200))[0]["LineNumber"]
            assert (await gw.realtime("Demo-1", no, "2026-12-12T12:00:00"))["actual"] == 800
        assert calls == ["catalog.test", "primary.test", "secondary.test"]

    asyncio.run(scenario())


def test_deepseek_contract():
    def respond(r):
        body = json.loads(r.content)
        assert body["model"] == "deepseek-flash" and r.url.path.endswith("/chat/completions")
        assert body["response_format"] == {"type": "json_object"}
        assert "x-demo-session" not in body["messages"][0]["content"]
        data = {
            "intent": "ppm",
            "line": "Demo-1",
            "shift": "A",
            "start": "2026-12-12T00:00:00",
            "end": "2026-12-13T00:00:00",
        }
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(data)}}]})

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as model:
            result = await plan(
                "昨天 A 班报废 PPM", {}, config(planner="model", deepseek_api_key="mock"), model
            )
            assert result.intent == "ppm" and result.shift == "A"

    asyncio.run(scenario())


def test_application_contract():
    q = Query(
        table="DemoMeasurements",
        filters=[
            Filter(field="LineKey", value="9001"),
            Filter(field="MeasuredAt", op="<", value="2026-12-13"),
        ],
        columns=["RunKey", "Name", "Value"],
    )
    d = draft(q)
    assert "9001" not in d["templateQuery"] and "2026" not in d["templateQuery"]
    assert "MeasuredAt < end_MeasuredAt" in d["templateQuery"]
    assert all(r["condition"] in d["templateQuery"] for r in d["requests"])
    assert json.loads(d["response"])["data"] == [{"RunKey": "long", "Name": "string", "Value": "string"}]


def test_pipe_disconnect_and_identity(monkeypatch):
    monkeypatch.setenv("CHATBI_SECRET", "fixture")

    def respond(request):
        data = json.loads(request.content)
        assert data["user"] == {"id": "a", "role": "user"} and data["chat_id"] == "real-chat"
        assert "private" not in request.content.decode()
        return httpx.Response(200, text='event: delta\ndata: {"text":"hello"}\n\n')

    original = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: original(transport=httpx.MockTransport(respond), **kw)
    )

    async def scenario():
        pipe = Pipe()
        pipe.valves.backend_url = "http://backend.test"
        result = [
            s
            async for s in pipe.pipe(
                {"messages": [{"role": "user", "content": "test"}], "chat_id": "fake"},
                {"id": "a", "role": "user", "valves": "private"},
                __chat_id__="real-chat",
            )
        ]
        assert result[0] == "hello" and "中断" in result[1]

    asyncio.run(scenario())
