import asyncio
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from ...core.config import METRICS, Problem, now
from ...query.compiler import Query
from ..master_data.service import resolve, shift
from ..result import Result, eq, require, window
from .hourly import _difference, _plan, _reading


def number(value):
    try:
        n = Decimal(str(value))
    except InvalidOperation:
        raise Problem("计数缺失或异常", "incomplete") from None
    if not n.is_finite() or n < 0 or n != int(n):
        raise Problem("计数不合法", "incomplete")
    return int(n)


def clock(value):
    t = datetime.fromisoformat(value)
    if t.utcoffset() not in (None, timedelta(0)):
        raise Problem("未知工厂时间偏移", "incomplete")
    return t.replace(tzinfo=None)


def duration(s):
    try:
        h, m, v = map(int, s.split(":"))
        if h >= 0 and 0 <= m < 60 and 0 <= v < 60:
            return h * 3600 + m * 60 + v
    except (ValueError, AttributeError):
        pass
    raise Problem("UTREL 时间格式无法解析", "incomplete")


def percentage(a, b):
    if not b:
        raise Problem("分母为零，无法计算", "empty")
    return f"{a} / {b} × 100% = {100 * a / b:.2f}%"


async def live(gw, p):
    line, no = await resolve(gw, p.line, p.no)
    if p.intent == "utrel":
        r = await gw.realtime(line, no)
        return Result(
            f"{line} UTREL（秒） "
            + percentage(duration(r.get("productiveDuration")), duration(r.get("plannedDuration"))),
            [r],
            source="Utilization",
        )
    stamp = now().isoformat()
    r = await gw.realtime(line, no, stamp)
    actual = number(r.get("actual"))
    ratio = percentage(actual, number(r["baseline"])) if r.get("baseline") else "目标缺失或为零，无法计算"
    return Result(f"{line} {stamp} 实时产量 {actual} 件，OEE {ratio}", [r], source="ANDON")


async def reports(gw, line, start, end, which=""):
    if not line:
        raise Problem("请指定产线")
    m = METRICS["production"]
    q = Query(table=m["table"], filters=[eq(m["line"], line), *window(m["time"], start, end)])
    checks = await gw.execute(q, "check_reports")
    if len(checks) != 1 or number(checks[0].get("Unversioned")):
        raise Problem("报工号或版本缺失", "incomplete")
    if not number(checks[0].get("SourceRows")):
        raise Problem("未查到生产报工", "empty")
    rows = await gw.checked_rows(q, "reports")
    if not rows:
        raise Problem("缺少去重后报工", "incomplete")
    seen = set()
    groups = []
    for r in rows:
        code = str(r.get("TeamKey") or "").strip()
        day = clock(r["WorkDate"])
        if which and which not in (code, r.get("TeamLabel")):
            continue
        a, b = clock(r["TeamStart"]), clock(r["TeamEnd"])
        if (
            not code
            or not start <= day < end
            or a >= b
            or (groups and clock(groups[-1]["Until"]) > a)
            or (day, code) in seen
            or not number(r["Reports"])
            or number(r["MissingValue"])
        ):
            raise Problem("报工版本、良品数或班次窗口不完整", "incomplete")
        seen.add((day, code))
        groups.append(
            {
                "Day": str(day.date()),
                "Shift": code,
                "LocalTime": a.isoformat(),
                "Until": b.isoformat(),
                "GoodOutput": number(r["GoodOutput"]),
            }
        )
    return require(groups)


async def history(gw, p):
    line = p.line or (await resolve(gw, p.line, p.no))[0]
    if p.current_shift:
        no = p.no or (await resolve(gw, line, ""))[1]
        current = await shift(gw, no)
        start, end = clock(current["opensAt"]), clock(current["closesAt"])
        candidates = await reports(
            gw, line, start.replace(hour=0, minute=0, second=0) - timedelta(days=1), end
        )
        groups = [g for g in candidates if clock(g["LocalTime"]) == start and clock(g["Until"]) == end]
        if len(groups) != 1:
            raise Problem("当前班次与已入库报工窗口未对齐", "incomplete")
        p.start, p.end, p.shift = start, end, groups[0]["Shift"]
    else:
        groups = await reports(gw, line, p.start, p.end, p.shift)
    source = METRICS["production"]["table"]
    total = sum(r["GoodOutput"] for r in groups)
    if p.intent == "ppm":
        if not p.shift or len(groups) != 1:
            raise Problem("请指定唯一生产日和班次以计算 PPM")
        r = groups[0]
        matched = await gw.checked_rows(Query(table=source), "scrap", line=line, start=r["LocalTime"])
        if (
            len(matched) != 1
            or not matched[0].get("ShiftRef")
            or clock(matched[0]["ShiftStartsAt"]) != clock(r["LocalTime"])
            or not number(matched[0]["SourceRows"])
            or number(matched[0]["MissingScrap"])
        ):
            raise Problem(f"良品 {total} 件，报废班次未匹配或不唯一，无法计算 PPM", "incomplete")
        waste = number(matched[0]["Scrap"])
        if not total + waste:
            raise Problem("分母为零，无法计算 PPM", "empty")
        ppm = round(waste * 1000000 / (total + waste), 2)
        r.update(Scrap=waste, PPM=ppm)
        return Result(
            f"{line} {r['Day']} {p.shift} 班良品 {total} 件，报废 PPM = {waste} / ({waste} + {total}) × 1,000,000 = {ppm:g}",
            groups,
            source=source + " + DemoQuality",
        )
    if not p.shift and p.grain != "shift":
        daily = {}
        for r in groups:
            daily[r["Day"]] = daily.get(r["Day"], 0) + r["GoodOutput"]
        groups = [{"Day": day, "GoodOutput": v} for day, v in daily.items()]
    return Result(
        f"{line} 按最新报工版本汇总良品 {total} 件",
        groups,
        "LocalTime" if "LocalTime" in groups[0] else "Day",
        "GoodOutput",
        grain="" if "LocalTime" in groups[0] else "day",
        source=source,
    )


async def hourly(gw, p):
    line, no = await resolve(gw, p.line, p.no)
    start, end = p.start, min(now(), p.end)
    if not timedelta(0) < end - start <= timedelta(days=7):
        raise Problem("取点区间须大于零且不超过七天，不能取未来时间")
    if p.shift:
        groups = await reports(gw, line, p.start, p.end, p.shift)
        if len(groups) != 1:
            raise Problem("请指定一个班次")
        start, end = clock(groups[0]["LocalTime"]), min(now(), clock(groups[0]["Until"]))
    elif p.current_shift:
        current = await shift(gw, no)
        start, end = clock(current["opensAt"]), min(now(), clock(current["closesAt"]))
        groups = [{"LocalTime": start.isoformat(), "Until": current["closesAt"]}]
    else:
        groups = await reports(gw, line, start.replace(hour=0, minute=0, second=0) - timedelta(days=1), end)
    if not timedelta(0) < end - start <= timedelta(days=7):
        raise Problem("该班次尚无有效的查询时段", "empty")
    p.start, p.end = start, end
    windows = [(clock(r["LocalTime"]), clock(r["Until"])) for r in groups]
    buckets = _plan(start, end, windows)

    async def read(t):
        try:
            r = await gw.realtime(line, no, t)
            observed = r.get("sampleAt", r.get("timestamp"))
            if observed is not None:
                try:
                    if clock(observed) != clock(t):
                        return t, None
                except (TypeError, ValueError):
                    return t, None
            return t, _reading({"status": "200", **r})
        except Problem as exc:
            if exc.code == "invalid_input":
                raise
            return t, None

    points = sorted({t for _, _, parts in buckets for pair in parts for t in pair})
    samples = dict(await asyncio.gather(*(read(t) for t in points)))
    rows = []
    for left, right, parts in buckets:
        v, reason = _difference(parts, samples)
        rows.append({"LocalTime": left, "Until": right, "GoodOutput": v, "Status": reason})
    valid = require([r["GoodOutput"] for r in rows if r["GoodOutput"] is not None])
    missing = len(rows) - len(valid)
    return Result(
        f"{line} ANDON 快照推算，有效区间小计 {sum(valid)} 件，缺测 {missing}/{len(rows)}",
        rows,
        "LocalTime",
        "GoodOutput",
        grain="hourly",
        status="partial" if missing else "ok",
        source="ANDON",
    )


async def timeseries(gw, p):
    m = METRICS[p.intent]
    if not gw.cfg.mock and m.get("mock_only"):
        raise Problem("该指标字段或线号映射尚待内网核实")
    if p.intent == "oee" and (p.shift or p.grain == "hour"):
        raise Problem("历史 OEE 仅支持生产日粒度")
    if p.intent == "utabs":
        p.start = p.start.replace(day=1)
    filters = window(m["time"], p.start, p.end)
    if p.intent == "oee":
        if p.line:
            filters.append(eq(m["line"], p.line))
    else:
        no = p.no or (await resolve(gw, p.line, p.no))[1]
        key = gw.routes["ct_locations"].get(no) if p.intent == "ct" else no
        if not key:
            raise Problem("历史 CT 线号派生规则未确认")
        filters.append(eq(m["line"], key))
    q = Query(table=m["table"], filters=filters, order=m["time"])
    from ...query.service import details

    preview = p.preview if not p.chart and p.output in ("summary", "preview") else 0
    rows, counts = await details(gw, [q], preview=preview, excel=p.output == "excel")
    note = f"，预览 {len(rows)} 条" if counts[q.table] > len(rows) else ""
    return Result(
        f"{m['value']} 共 {counts[q.table]} 条{note}，沿用源表计量口径",
        rows,
        m["time"],
        m["value"],
        m["line"],
        {"oee": "day", "ct": "day", "hour_ct": "hour", "utabs": "month"}.get(p.intent, ""),
        counts,
        source=q.table,
    )
