from ...core.config import METRICS, Problem
from ...query.compiler import Filter, Query
from ...query.service import details
from ..result import Result, base_query, eq, require

EVENT = (
    "AlertKey",
    "WorkLine",
    "WorkDate",
    "Sku",
    "CellCode",
    "TeamKey",
    "TeamLabel",
)
LOSS = ("WorkLine", "StopDetail", "OperationGroup")


async def quality(gw, p, state):
    reaction = p.intent == "reaction"
    q = base_query(p)
    if p.event:
        q.filters.append(eq("AlertKey", p.event))
    if p.follow:
        previous = state.get("events", [])
        if p.event:
            previous = [e for e in previous if e.get("AlertKey") == p.event]
            if len(previous) != 1:
                raise Problem("事件代码未唯一命中，请补充日期、产线与工位", "ambiguous")
            p.index = 1
        if (
            not previous
            or state.get("event_count", len(previous)) > 1
            and not p.index
            or p.index > len(previous)
        ):
            raise Problem("请指定上一轮事件的序号或事件代码", "ambiguous")
        event = previous[max(0, p.index - 1)]
        if reaction:
            if "AlertKey" not in event:
                raise Problem("未找到可追问的质量事件")
            q.filters = [eq(k, v) for k, v in event.items()]
        else:
            if p.output in ("excel", "verify"):
                raise Problem("相似原因仅为历史样本，请指定产线和日期查询停机明细后导出")
            return await reasons(gw, event)
    if p.grain == "hour":
        raise Problem("当前表缺少已确认的小时级业务时间")
    if not reaction and p.loss_type:
        q.filters.append(eq("StopType", p.loss_type))
    rows, counts = await details(
        gw,
        [q],
        preview=p.preview if p.output in ("summary", "preview") and not p.chart else 0,
        excel=p.output == "excel",
    )
    state["event_count"] = counts[q.table]
    state["events"] = [{k: r[k] for k in (EVENT if reaction else LOSS) if r.get(k)} for r in rows[:100]]
    if reaction:
        for r in rows:
            a, b = r.get("BadUnits"), r.get("AlarmThreshold")
            if a is not None and b is not None:
                r["达到反应极限"] = float(a) >= float(b)
        return Result(
            f"质量事件 {counts[q.table]} 条，状态沿用源表",
            rows,
            "WorkDate",
            "BadUnits",
            "CellCode",
            "day",
            counts,
            source=q.table,
        )
    dimension = p.dimension or "StopType"
    if dimension not in ("StopType", "StopGroup", "CellCode", "OperationGroup", "WorkLine"):
        raise Problem("不支持的损失维度")
    text = f"停机记录 {counts[q.table]} 条"
    if p.output != "preview":
        agg = await gw.execute(
            Query(table=q.table, filters=q.filters, aggregate="sum", value="LostDuration")
        )
        text += f"，损失合计 {require(agg)[0]['Metric']}（原表单位）"
    return Result(text, rows, "WorkDate", "LostDuration", dimension, "day", counts, source=q.table)


async def reasons(gw, event):
    if not event.get("WorkLine"):
        raise Problem("需要已确认的损失产线")
    for field, op in [
        ("StopDetail", "=~"),
        ("StopDetail", "contains"),
        ("OperationGroup", "=~"),
    ]:
        if not event.get(field):
            continue
        q = Query(
            table=METRICS["downtime"]["table"],
            filters=[eq("WorkLine", event["WorkLine"]), Filter(field=field, op=op, value=event[field])],
            columns=["WorkDate", *LOSS, "StopReason", "StopNotes"],
            order="WorkDate",
            descending=True,
        )
        rows = await gw.execute(q, limit=50)
        rows = [r for r in rows if r.get("StopReason") or r.get("StopNotes")]
        if rows:
            return Result(
                "同工艺历史参考"
                if field == "OperationGroup"
                else "相似损失历史记录（最近 50 条中有记录的样本）",
                rows,
                source=q.table,
            )
    raise Problem("未找到相关历史原因或处理记录", "empty")
