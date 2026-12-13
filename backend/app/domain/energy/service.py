from ...core.config import METRICS
from ...query.compiler import Query
from ...query.service import details
from ..result import Result, base_query, eq, require


async def energy(gw, p):
    if p.intent == "meters":
        q = base_query(p)
        for k, v in (("BU", p.bu), ("DepartmentKey", p.cost_center), ("MeterKey", p.meter)):
            if v:
                q.filters.append(eq(k, v))
        rows, counts = await details(gw, [q], excel=p.output == "excel")
        return Result("表计映射", rows, counts=counts, source=q.table)
    m = METRICS[p.intent]
    kind = "电能" if p.intent == "electric" else "气能"
    filters = [
        eq(k, v).model_dump()
        for k, v in (
            ("AreaLabel", p.line),
            ("BU", p.bu),
            ("DepartmentKey", p.cost_center),
            ("MeterKey", p.meter),
        )
        if v
    ]
    grain = p.grain or "hour"
    dim = p.dimension or "AreaLabel"
    rows = require(
        await gw.checked_rows(
            Query(table=m["table"], filters=[eq("Channel", m["identifier"])]),
            "energy",
            start=p.start.isoformat(),
            end=p.end.isoformat(),
            grain=grain,
            dimension=dim,
            filters=filters,
        )
    )
    bad = 0
    for r in rows:
        if r["InvalidMeters"]:
            bad += r["InvalidMeters"]
            r["Consumption"] = None
    subtotal = sum(r["Consumption"] for r in rows if r["Consumption"] is not None)
    note = f"有效桶小计 {subtotal:g}" if any(r["Consumption"] is not None for r in rows) else "无有效读数"
    return Result(
        f"{kind}按{('小时' if grain == 'hour' else '日')}逐表计差值乘倍率，{note}，异常表计桶 {bad}",
        rows,
        "Bucket",
        "Consumption",
        dim,
        grain,
        status="partial" if bad else "ok",
        source=m["table"] + " + DemoMeters",
        label=kind + "消耗量",
    )
