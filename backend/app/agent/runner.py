import asyncio
import hashlib
import json
import re
import time
from datetime import datetime, timedelta
from urllib.parse import urlencode

from ..adapters.client import trace
from ..artifacts.excel import export
from ..core.config import LIMITS, MES, Problem, now
from ..domain.energy.service import energy
from ..domain.interface_application.service import application
from ..domain.master_data.service import master, resolve, shift
from ..domain.mes.service import mes, query_data
from ..domain.production.service import clock, history, hourly, live, timeseries
from ..domain.quality.service import quality
from ..domain.result import Result, require
from ..query.service import bounded, schema
from ..security.access import authorize
from ..visualization.charts import lock, render
from ..visualization.statistics import _xlsx_records, list_items, statistics
from .planner import plan


def table(rows):
    def escape(v):
        return (
            str(v if v is not None else "—")
            .replace("|", "\\|")
            .replace("\n", " ")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
        )

    cols = list(dict.fromkeys(k for r in rows for k in r))

    def line(values):
        return "| " + " | ".join(map(escape, values)) + " |"

    return "\n".join(
        [line(cols), line(["---"] * len(cols)), *(line([r.get(c) for c in cols]) for r in rows)]
    )


async def query(gw, p, state):
    kind = p.intent
    if p.line and p.no:
        p.line, p.no = await resolve(gw, p.line, p.no)
    if (
        p.no
        and not p.line
        and kind in ("oee", "downtime", "reaction", "meters", "gas", "electric", "equipment")
    ):
        p.line = (await resolve(gw, "", p.no))[0]
    if p.current_shift and kind in ("downtime", "reaction"):
        no = p.no or (await resolve(gw, p.line, p.no))[1]
        current = await shift(gw, no)
        if not current.get("teamCode"):
            raise Problem("当前班次编码未核实", "incomplete")
        p.shift = current["teamCode"]
        p.start = clock(current["opensAt"]).replace(hour=0, minute=0, second=0)
        p.end = p.start + timedelta(days=1)
    if p.current_shift and kind in ("process", "items", "struct", "live_ct", "hour_ct"):
        no = p.no or (await resolve(gw, p.line, p.no))[1]
        window = await shift(gw, no)
        p.start, p.end = clock(window["opensAt"]), min(now(), clock(window["closesAt"]))
    if kind in ("production", "ppm"):
        return await history(gw, p)
    if kind in ("utrel", "live"):
        return await live(gw, p)
    if kind == "hourly":
        return await hourly(gw, p)
    if kind in ("utabs", "oee", "ct", "live_ct", "hour_ct"):
        return await timeseries(gw, p)
    if kind in ("electric", "gas", "meters"):
        return await energy(gw, p)
    if kind in ("reaction", "downtime"):
        return await quality(gw, p, state)
    if kind in ("items", "process", "trace", "struct"):
        return await mes(gw, p)
    if kind == "custom":
        if p.query.table in MES:
            # User/model-facing filter bounds always use Beijing time, including custom queries.
            converted = p.query.model_copy(deep=True)
            for f in converted.filters:
                if f.field == "MeasuredAt":
                    if f.op not in ("==", ">=", "<"):
                        raise Problem("请提供明确的北京时间边界")
                    dt = datetime.fromisoformat(str(f.value))
                    if dt.tzinfo:
                        raise Problem("时间参数应当为不带偏移的北京时间")
                    f.value = (dt - timedelta(hours=8)).isoformat()
            return await query_data(gw, p, [converted])
        return await query_data(gw, p, [p.query])
    if kind == "schema":
        return Result(p.table + " 字段定义", await schema(gw, p.table), source="Schema")
    if kind in ("equipment", "line"):
        rows = await master(gw, p.line, p.no, kind == "equipment")
        return Result(f"共 {len(rows)} 条主数据", rows, source="Catalog")
    if kind == "shift":
        no = p.no or (await resolve(gw, p.line, p.no))[1]
        return Result("当前班次", [await shift(gw, no)], source="MES Shift")
    raise Problem("无法执行该业务计划")


def workbook(path, p, mock):
    if p.intent == "list_items":
        return Result(
            "测试项与频次", require(list_items(path, p.names[0] if p.names else "")), source="Excel"
        ), None
    if not p.names:
        raise Problem("请指定工作簿中的测试项名称，可用双引号标注")
    if p.gif or p.interactive:
        rows = []
        for r in _xlsx_records(path):
            if r.get("Name") in p.names:
                rows.append(r)
                if len(rows) > LIMITS["chart_rows"]:
                    raise Problem("工作簿超过绘图行数限制", "over_limit")
        time_col = "LocalTime" if rows and "LocalTime" in rows[0] else "MeasuredAt"
        return Result("工作簿测试项", require(rows), time_col, "Value", "Name", source="Excel"), None
    with lock:
        out = statistics(path, p.names, p.chart, mock, "latest" if p.latest else "error", p.group_column)
    if out["status"] != "success":
        raise Problem(out["message"], out["status"])
    summary = [dict(Name=k, **v) for k, v in out["summary"].items()]
    return Result(
        "测试项统计，排除无效值 "
        + json.dumps(out["excluded"], ensure_ascii=False)
        + "\n\n"
        + json.dumps(out["details"], ensure_ascii=False),
        summary,
        source="Excel",
    ), out["path"]


def check_scope(p):
    if p.intent in ("oee", "production", "downtime", "reaction") and p.grain == "hour":
        raise Problem("历史表无法提供该小时粒度")
    if p.intent == "oee" and (p.shift or p.current_shift):
        raise Problem("历史 OEE 仅支持日期级查询")
    if p.current_shift and (p.explicit_time or p.shift):
        raise Problem("请在当前班次和指定日期班次之间选择一种时间范围")
    if p.intent == "ppm" and not (p.current_shift or (p.shift and p.explicit_time)):
        raise Problem("请明确生产日和班次，或指定当前班次", "clarify")
    if p.output == "excel" and p.intent in ("excel", "list_items", "schema"):
        raise Problem("请指定需要导出的业务数据")
    if p.intent == "custom" and p.query.table == "DemoReports" and p.query.aggregate:
        raise Problem("产量汇总请使用按报工版本去重的生产指标")
    if p.intent in ("electric", "energy", "gas") and (p.grain == "shift" or p.shift or p.current_shift):
        raise Problem("能耗暂支持按小时或日汇总")
    if p.shift and p.intent not in ("production", "ppm", "hourly", "reaction", "downtime"):
        raise Problem("该指标不支持指定班次，请明确起止时间")


def file_event(store, cfg, key, path, title):
    aid = store.register(key, path)
    url = cfg.public_url.rstrip("/") + "/artifacts/" + aid + "?" + urlencode({"chat_id": key[1]})
    return (
        "chart" if path.suffix == ".html" else "artifact",
        {"id": aid, "url": url, "title": title, "kind": path.suffix[1:]},
    )


async def run(app, req, request_id, emit):
    cfg, store, gw = app.cfg, app.store, app.gateway
    key = (req.user.id, req.chat_id)
    role = req.user.role
    last = req.messages[-1]
    text = last.content.strip() if last.role == "user" else ""
    if not text:
        raise Problem("未收到用户消息")
    started = time.monotonic()
    action = "query"
    status = "error"
    source = ""
    counts = {}

    def log(*args):
        store.audit(key, request_id, *args)

    token = trace.set(log)
    prefix = "**模拟数据**　" if cfg.mock else ""
    try:
        authorize(role, "query")
        with store.session(key) as state:
            await emit("status", {"description": "解析问题与查询范围"})
            confirm = text in ("确认申请", "确认提交申请", "确认提交")
            images = []
            p = None
            if confirm or re.fullmatch(
                r"(?:帮我|请)?(?:申请|生成)(?:一下|这个|该)?\s*(?:WAREHOUSE\s*)?(?:数据)?(?:接口|API)(?:申请|草稿)?[。！]?",
                text,
                re.IGNORECASE,
            ):
                action = "confirm" if confirm else "draft"
                authorize(role, "apply")
                results = [await application(gw, store, key, state, confirm)]
            elif text in ("取消申请", "取消提交"):
                state.pop("draft", None)
                results = [Result("已取消待确认申请")]
            else:
                state.pop("draft", None)
                state.pop("verified", None)
                p = await plan(text, state, cfg, app.model)
                check_scope(p)
                # Some domains resolve the requested production day into actual shift boundaries.
                # Keep the request so a follow-up export uses the same original selection.
                selection = p.model_dump(mode="json")
                action = p.intent
                if p.output == "excel":
                    authorize(role, "export")
                await emit("status", {"description": "核验数据来源与业务口径"})
                if not p.follow:
                    state.pop("events", None)
                if p.intent in ("excel", "list_items"):
                    if not state.get("xlsx"):
                        raise Problem("请先在当前会话导出 Excel")
                    path = store.path(key, state["xlsx"])
                    result, image = await asyncio.to_thread(workbook, path, p, cfg.mock)
                    if image:
                        images.append(file_event(store, cfg, key, image, "测试项统计图"))
                    results = [result]
                elif p.intent == "energy":
                    results = await asyncio.gather(
                        *(query(gw, p.model_copy(update={"intent": k}), state) for k in ("electric", "gas"))
                    )
                else:
                    results = [await query(gw, p, state)]
                state["last"] = selection
            chunks = []
            for r in results:
                source = r.source
                counts.update(r.counts)
                if r.verified:
                    state["verified"] = r.verified.model_dump()
                if p and p.output == "excel":
                    await emit("status", {"description": "写入已核实的数据"})
                    path = await asyncio.to_thread(export, store.root, r.rows, cfg.mock)
                    event = file_event(store, cfg, key, path, f"Excel · {len(r.rows)} 行")
                    images.append(event)
                    state["xlsx"] = event[1]["id"]
                elif p and p.chart and (p.intent != "excel" or p.gif or p.interactive):
                    await emit("status", {"description": "核对缺测区间并生成图表"})
                    path, title, gaps = await render(store.root, r, p, cfg)
                    images.append(file_event(store, cfg, key, path, title))
                    if gaps:
                        r.text += f"。图中留白 {gaps} 个时段。"
                answer = r.text
                if source:
                    answer += "\n\n来源 · " + source
                if (
                    p
                    and not p.follow
                    and p.intent
                    not in (
                        "trace",
                        "live",
                        "utrel",
                        "line",
                        "equipment",
                        "shift",
                        "schema",
                        "custom",
                        "list_items",
                        "excel",
                        "meters",
                    )
                ):
                    answer += f"　{p.start:%Y-%m-%d %H:%M} 至 {p.end:%Y-%m-%d %H:%M}（不含终点）"
                if (
                    p
                    and p.output not in ("excel", "verify")
                    and r.rows
                    and (not p.chart or p.intent == "excel" and not p.interactive and not p.gif)
                ):
                    sample = bounded(r.rows, p.preview)
                    if len(sample) < len(r.rows):
                        answer += f"　仅展示前 {len(sample)} 条"
                    answer += "\n\n" + table(sample)
                chunks.append(answer)
            output = prefix + "\n\n".join(chunks)
            if len(output) > LIMITS["characters"]:
                output = output[: LIMITS["characters"] - 40] + "\n\n展示达到字符上限，请缩小范围或导出。"
            for i in range(0, len(output), 96):
                await emit("delta", {"text": output[i : i + 96]})
                await asyncio.sleep(0)
            for event, data in images:
                await emit(event, data)
            status = "partial" if any(r.status == "partial" for r in results) else "ok"
            return status
    except Problem as exc:
        status = exc.code
        raise
    except asyncio.CancelledError:
        status = "cancelled"
        raise
    finally:
        trace.reset(token)
        log(
            action,
            source,
            hashlib.sha256(req.message_id.encode()).hexdigest()[:16],
            counts,
            (time.monotonic() - started) * 1000,
            status,
        )
