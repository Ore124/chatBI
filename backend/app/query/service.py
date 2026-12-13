import json
from datetime import UTC, datetime

from ..core.config import LIMITS, MES, SCHEMAS, TZ, Problem
from .compiler import Query


def localize(row):
    row = row.copy()
    if row.get("MeasuredAt"):
        dt = datetime.fromisoformat(row["MeasuredAt"])
        row["MeasuredAt"] = (
            (dt if dt.tzinfo else dt.replace(tzinfo=UTC)).astimezone(TZ).replace(tzinfo=None).isoformat(" ")
        )
    return row


async def schema(gw, name):
    spec = SCHEMAS.get(name)
    if not spec:
        raise Problem("表未登记")
    if name in MES:
        return [{"ColumnName": k, "ColumnType": v} for k, v in spec["fields"].items()]
    if name not in gw.cache:
        rows = await gw.execute(Query(table=name), "schema")
        if not rows or any(not r.get("ColumnName") or r.get("TableName") != name for r in rows):
            raise Problem("未确认表结构", "incomplete")
        allowed = [r for r in rows if r["ColumnName"] in spec["fields"]]
        if not allowed:
            raise Problem("源表与字段登记不一致", "incomplete")
        gw.cache[name] = allowed
    return gw.cache[name]


async def details(gw, queries, preview=0, excel=False):
    """All tables are counted independently. No automatic retries with smaller limits."""
    counts = {}
    for q in queries:
        if q.aggregate:
            raise Problem("明细不接受聚合")
        r = await gw.execute(q, "count")
        if len(r) != 1 or type(n := r[0].get("Total", r[0].get("Count"))) is not int or n < 0:
            raise Problem("服务端计数无效", "incomplete")
        counts[q.table] = n
    if excel and sum(counts.values()) > 1048575:
        raise Problem("超出 Excel 单表行数上限", "over_limit")
    rows = []
    for q in queries:
        n = counts[q.table]
        if not n:
            continue
        part = await gw.execute(q, limit=preview)
        expected = min(preview, n) if preview else n
        if expected != len(part):
            raise Problem(
                f"{q.table} 计数 {n}，应返回 {expected} 行，收到 {len(part)} 行，完整性校验失败",
                "incomplete",
            )
        for row in part:
            if q.table in MES:
                row = localize(row)
            if len(queries) > 1:
                row = dict(row, SourceTable=q.table)
            rows.append(row)
    if not rows:
        raise Problem("该范围未查到数据", "empty")
    if preview:
        if len(queries) > 1:
            rows.sort(key=lambda r: str(r.get("MeasuredAt", "")))
        rows = bounded(rows, preview)
    return rows, counts


def bounded(rows, n):
    out = []
    length = 2
    for r in rows[: min(n, LIMITS["preview"])]:
        length += len(json.dumps(r, ensure_ascii=False, default=str)) + 2
        if length > LIMITS["characters"]:
            break
        out.append(r)
    if rows and not out:
        raise Problem("单行内容过长，请减少字段", "too_large")
    return out
