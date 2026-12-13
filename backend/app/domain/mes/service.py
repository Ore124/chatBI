from ...core.config import LIMITS, METRICS, SCHEMAS, Problem
from ...query.compiler import Filter, Query
from ...query.service import details
from ..master_data.service import resolve
from ..result import Result, eq, window


async def mes(gw, p):
    no = p.no or (await resolve(gw, p.line, p.no))[1] if p.line else p.no
    common = [eq(k, v) for k, v in (("LineKey", no), ("StationKey", p.station)) if v]
    time = window("MeasuredAt", p.start, p.end, utc=True)
    if p.intent == "process":
        q = Query(
            table="DemoRuns",
            filters=common + time + ([eq("StepCode", p.process)] if p.process else []),
            order="MeasuredAt",
        )
        if p.output == "summary":
            stats = await gw.execute(q, "process")
            if len(stats) != 1 or not stats[0].get("Total"):
                raise Problem("工序无记录", "empty")
            r = stats[0]
            return Result(
                f"工序合格率 {r['OK']} / {r['Total']} = {r['OK'] / r['Total']:.2%}，非良品 {r['NOK']}",
                stats,
                source=q.table,
            )
        return await query_data(gw, p, [q])
    note = ""
    if p.intent == "trace":
        if not p.component:
            raise Problem("请提供组件 DMC")
        q = Query(
            table="DemoParts",
            filters=common + [eq("PartKey", p.component)] + (time if p.explicit_time else []),
            order="MeasuredAt",
        )
        matches, _ = await details(gw, [q])
        if any(not r.get("SerialKey") for r in matches):
            raise Problem("DMC 映射存在空产品标识，无法完成追溯", "incomplete")
        ids = sorted({r["SerialKey"] for r in matches})
        if len(ids) > LIMITS["identifiers"]:
            raise Problem("超过 500 个关联产品，请缩小范围", "over_limit")
        if p.mapping_only:
            return Result(f"关联 {len(ids)} 个产品", matches, source=q.table)
        common.append(Filter(field="SerialKey", op="in", value=ids))
        note = f"DMC 关联 {len(ids)} 个产品，"
    else:
        common += time
    if p.product:
        common.append(eq("SerialKey", p.product))
    if p.names:
        common.append(
            eq("Name", p.names[0]) if len(p.names) == 1 else Filter(field="Name", op="in", value=p.names)
        )
    tables = METRICS["items"]["tables"]
    if p.intent == "struct":
        tables = tables[:1]
    queries = [Query(table=t, filters=common, order="MeasuredAt") for t in tables]
    result = await query_data(gw, p, queries)
    result.text = note + result.text
    return result


async def query_data(gw, p, queries):
    q = queries[0]
    if q.table not in SCHEMAS or not gw.cfg.mock and SCHEMAS[q.table].get("mock_only"):
        raise Problem("表未登记或尚未核实")
    if q.aggregate:
        rows = await gw.checked_rows(q)
        if not rows:
            raise Problem("未查到统计结果", "empty")
        time_key = next((k for k in q.group if SCHEMAS[q.table]["fields"][k] == "datetime"), "")
        category = next((k for k in q.group if k != time_key), "")
        if time_key == "MeasuredAt" and SCHEMAS[q.table].get("utc"):
            from ...query.service import localize

            rows = [localize(r) for r in rows]
        return Result(
            "服务端聚合结果",
            rows,
            time_key,
            "Metric",
            category,
            source=q.table,
        )
    preview = p.preview if p.output in ("summary", "preview") and not p.chart else 0
    rows, counts = await details(gw, queries, preview, excel=p.output == "excel")
    text = f"共 {sum(counts.values())} 条，" + (
        "预览 " + str(len(rows)) + " 条" if preview else "逐表计数校验通过"
    )
    if len(counts) > 1:
        text += "，" + "，".join(f"{t} {n} 条" for t, n in counts.items())
    if any(SCHEMAS[t].get("utc") for t in counts):
        text += "，测试时间为北京时间"
    verified = None
    if q.table == "DemoMeasurements" and len(queries) == 1 and q.filters:
        # A draft may only include known fields actually returned by this query.
        fields = [c for c in (q.columns or SCHEMAS[q.table]["fields"]) if c in rows[0]]
        if fields and (not q.columns or fields == q.columns):
            verified = q.model_copy(update={"columns": fields})
    return Result(
        text,
        rows,
        "MeasuredAt",
        "Value",
        "Name",
        counts=counts,
        source=" + ".join(counts),
        verified=verified,
    )
