from collections import defaultdict
from datetime import datetime, timedelta
from math import isfinite
from statistics import mean
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request, Response

from backend.app.core.config import SCHEMAS, now
from backend.app.query.compiler import Query, compile_query

from .data import LINES, boards, dates, readings, samples, shift_at, snapshot

app = FastAPI(title="ChatBI 模拟制造接口")
app.state.fault = ""


@app.post("/demo/session")
def login(body: dict, response: Response):
    if "username" not in body or "password" not in body:
        raise HTTPException(400)
    response.headers["x-demo-session"] = uuid4().hex
    return {"message": "success"}


@app.post("/demo/catalog")
def catalog(body: dict):
    f = body["criteria"][0]
    if not body["account"] or f["comparison"] != "=":
        raise HTTPException(400)
    data = [
        {"DisplayLine": k, "LineNumber": v}
        for k, v in LINES.items()
        if (k if f["field"] == "DisplayLine" else v).lower() == f["term"].lower()
    ]
    if "EQUIPMENT" in body["resource"]:
        data = [
            dict(
                r,
                MachineKey="EQ" + str(i),
                STATION=str(i * 10),
                STATUS="运行",
                MachineLabel="工位" + str(i),
            )
            for r in data
            for i in range(1, 5)
        ]
    start = (body["pageIndex"] - 1) * body["pageSize"]
    return {"data": {"records": data[start : start + body["pageSize"]]}}


@app.get("/demo/shifts/{no}")
def shift(no: str):
    return {"data": shift_at(now())} if no in LINES.values() else {"data": {}}


@app.get("/demo/counters")
def andon(request: Request, lineKey: str, sampleAt: str):
    if (
        request.url.hostname == "offline.test"
        or app.state.fault == "fallback"
        and request.url.hostname == "primary.test"
    ):
        raise HTTPException(503)
    dt = datetime.fromisoformat(sampleAt)
    if len(lineKey) != 12 or dt.tzinfo:
        raise HTTPException(400)
    return (
        snapshot(dt, lineKey.lstrip("0"))
        if dt.date() in {d.date() for d in dates()}
        else {}
    )


@app.get("/demo/utilization")
def utilization(lineKey: str):
    return {
        "productiveDuration": "04:00:00",
        "plannedDuration": "05:00:00",
        "processed": 800,
    }


@app.post("/demo/requests")
def apply(body: dict):
    if (
        not body["templateQuery"].startswith("declare query_parameters")
        or "DemoMeasurements" not in body["templateQuery"]
    ):
        raise HTTPException(400)
    return {"data": {"id": "SIM-" + uuid4().hex[:10]}}


def matches(r, filters):
    for f in filters:
        k, op, v = f["field"], f["op"], f["value"]
        a = r.get(k)
        if a is None:
            return False
        if op == "in":
            if a not in v:
                return False
            continue
        if isinstance(a, str) and "T" in a and a[:4].isdigit():
            a = a.replace("Z", "")
        if (
            op == "=="
            and a != v
            or op == "=~"
            and str(a).lower() != str(v).lower()
            or op == "contains"
            and str(v).lower() not in str(a).lower()
        ):
            return False
        if op == ">=" and a < v or op == "<" and a >= v:
            return False
    return True


def group(rows, fields):
    buckets = defaultdict(list)
    for r in rows:
        buckets[tuple(r.get(f) for f in fields)].append(r)
    for values, part in buckets.items():
        yield dict(zip(fields, values)), part


def energy(rows, p):
    meters = {b["MeterKey"]: b for b in boards() if matches(b, p["filters"])}
    values = defaultdict(list)
    for r in rows:
        t = r["Date"][:10] + "T" + r["Time"]
        if p["start"] <= t < p["end"] and r["MeterKey"] in meters:
            key = t[:13] + ":00:00" if p["grain"] == "hour" else r["Date"]
            values[(key, r["MeterKey"])].append(r["Value"])
    totals = defaultdict(lambda: [0, 0])
    for (t, num), vs in values.items():
        b = meters[num]
        result = totals[t, b[p["dimension"]]]
        try:
            ratio = float(b["ScaleFactor"])
            if len(vs) < 2 or not isfinite(ratio):
                raise ValueError()
            result[0] += (max(vs) - min(vs)) * ratio
        except (TypeError, ValueError):
            result[1] += 1
    return [
        dict(Bucket=t, Consumption=v, InvalidMeters=e, **{p["dimension"]: d})
        for (t, d), (v, e) in sorted(totals.items())
    ]


def evaluate(q, op, p):
    name = q.table
    if op == "schema":
        return [
            {
                "TableName": name,
                "ColumnName": k,
                "ColumnType": v,
                "DocString": "模拟字段",
            }
            for k, v in SCHEMAS[name]["fields"].items()
        ]
    if op == "scrap":
        if p["line"] == "Demo-3":
            return []
        return [
            {
                "ShiftRef": "S" + str(i),
                "ShiftStartsAt": p["start"],
                "SourceRows": 2,
                "Scrap": 20,
                "MissingScrap": 0,
            }
            for i in range(2 if p["line"] == "Demo-2" else 1)
        ]
    days = sorted(set(dates()))
    # Skip entire days outside the requested interval before generating plant rows.
    for f in q.filters:
        if f.field not in (
            "MeasuredAt",
            "WorkDate",
            "CycleDay",
            "Hour",
            "Month",
        ):
            continue
        if f.op in (">=", "<"):
            t = datetime.fromisoformat(f.value).replace(tzinfo=None)
            days = [
                d
                for d in days
                if (d + timedelta(days=1) > t if f.op == ">=" else d < t)
            ]
    if op == "energy":
        days = [
            d
            for d in days
            if d.isoformat() < p["end"]
            and (d + timedelta(days=1)).isoformat() > p["start"]
        ]
    if name == "DemoMeters":
        src = boards()
    elif name in ("DemoPower", "DemoGas"):
        src = (r for d in days for r in readings(d, name == "DemoGas"))
    else:
        src = (r for d in days for r in samples(d).get(name, []))
    filters = [f.model_dump() for f in q.filters]
    rows = [r for r in src if matches(r, filters)]
    if op == "count":
        return [{"Total": len(rows)}]
    if op == "energy":
        return energy(rows, p)
    if op == "check_reports":
        return [
            {
                "SourceRows": len(rows),
                "Unversioned": sum(
                    not r.get("ReportKey") or r.get("Revision") is None for r in rows
                ),
            }
        ]
    if op == "reports":
        latest = [
            max(g, key=lambda r: (r["Revision"], r["UpdatedAt"]))
            for _, g in group(rows, ["WorkLine", "WorkDate", "ReportKey"])
        ]
        return [
            dict(
                k,
                Reports=len(g),
                MissingValue=0,
                GoodOutput=sum(r["AcceptedCount"] for r in g),
            )
            for k, g in group(
                latest,
                [
                    "WorkLine",
                    "WorkDate",
                    "TeamKey",
                    "TeamLabel",
                    "TeamStart",
                    "TeamEnd",
                ],
            )
        ]
    if op == "process":
        ok = sum(r["Result"] == 1 for r in rows)
        return [{"Total": len(rows), "OK": ok, "NOK": len(rows) - ok}]
    if q.aggregate:
        fn = {"count": len, "sum": sum, "avg": mean, "min": min, "max": max}[
            q.aggregate
        ]
        rows = [
            dict(k, Metric=fn([r.get(q.value) for r in g]))
            for k, g in group(rows, q.group)
        ]
    else:
        fields = q.columns or SCHEMAS[q.table]["fields"]
        rows = [{f: r[f] for f in fields if f in r} for r in rows]
    if q.order:
        rows.sort(key=lambda r: r[q.order], reverse=q.descending)
    return rows


@app.post("/demo/analytics")
def query(body: dict, request: Request):
    if (
        not request.headers.get("x-demo-session")
        or request.headers.get("Authorization")
        != "Bearer " + request.headers["x-demo-session"]
    ):
        raise HTTPException(401)
    plan = body["mock_plan"]
    q = Query.model_validate(plan["query"])
    op, n, p = plan["operation"], plan["limit"], plan["params"]
    expected = compile_query(q, op, n, **p)
    if plan.get("output_count"):
        expected += " | summarize Total=count()"
    if body["kql"] != expected:
        raise HTTPException(422)
    rows = evaluate(q, op, p)
    if plan.get("output_count"):
        rows = [{"Total": len(rows)}]
    elif app.state.fault == "truncate" and op in ("rows", "reports", "energy"):
        rows = rows[:-1]
    if app.state.fault == "limit":
        return {"message": "quota exceeded", "data": []}
    return {"message": "success", "data": rows[:n] if n else rows}
