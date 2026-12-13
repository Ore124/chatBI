"""The model proposes data requests only. Approval is a separate literal user command."""

import json
import re
from datetime import datetime, timedelta
from typing import Literal

from pydantic import Field, ValidationError

from ..core.config import METRICS, SCHEMAS, Problem, now
from ..query.compiler import Query, Strict

DAY = timedelta(days=1)


class Plan(Strict):
    intent: Literal[
        "production",
        "ppm",
        "live",
        "hourly",
        "utrel",
        "utabs",
        "ct",
        "live_ct",
        "hour_ct",
        "oee",
        "downtime",
        "reaction",
        "meters",
        "energy",
        "gas",
        "electric",
        "items",
        "struct",
        "process",
        "trace",
        "equipment",
        "line",
        "shift",
        "schema",
        "custom",
        "excel",
        "list_items",
    ]
    line: str = ""
    no: str = ""
    shift: str = ""
    start: datetime
    end: datetime
    current_shift: bool = False
    explicit_time: bool = False
    grain: Literal["", "day", "hour", "shift"] = ""
    dimension: str = ""
    bu: str = ""
    cost_center: str = ""
    meter: str = ""
    component: str = ""
    product: str = ""
    mapping_only: bool = False
    station: str = ""
    process: str = ""
    names: list[str] = Field(default_factory=list, max_length=8)
    event: str = ""
    loss_type: str = ""
    follow: bool = False
    index: int = Field(0, ge=0, le=100)
    table: str = ""
    query: Query | None = None
    output: Literal["summary", "preview", "excel", "verify"] = "summary"
    preview: int = Field(20, ge=1, le=100)
    chart: Literal[
        "", "trend", "ranking", "pareto", "subplots", "scatter", "histogram", "boxplot", "spc"
    ] = ""
    gif: bool = False
    interactive: bool = False
    latest: bool = False
    top_n: int = Field(8, ge=1, le=15)
    group_column: Literal["StationKey", "VariantKey"] = "StationKey"


def match(pattern, text, default=""):
    hit = re.search(pattern, text, re.IGNORECASE)
    return hit.group(1) if hit else default


def period(text, t):
    day = t.replace(hour=0, minute=0, second=0)
    ds = re.findall(r"\d{4}-\d{2}-\d{2}(?:[T ]\d{1,2}:\d{2}(?::\d{2})?)?", text)
    n = match(r"(?:近|过去)\s*(\d+)\s*天", text)
    start = day - DAY * (
        int(n) - 1 if n else 2 if "前天" in text else 1 if "昨天" in text or "昨日" in text else 0
    )
    end = day + DAY if n else start + DAY
    if ds:
        start = datetime.fromisoformat(ds[0])
        end = (
            (datetime.fromisoformat(ds[1]) + (DAY if len(ds[1]) == 10 else timedelta(0)))
            if len(ds) > 1
            else start.replace(hour=0, minute=0, second=0) + DAY
        )
    times = re.findall(r"(?<!\d)(\d{1,2}:\d{2})(?!:)", text)
    if len(times) == 2 and len(ds) < 2:
        a, b = [datetime.strptime(s, "%H:%M").time() for s in times]
        start = datetime.combine(start.date(), a)
        end = datetime.combine(start.date(), b)
        if end <= start:
            end += DAY
    return {
        "start": start,
        "end": end,
        "explicit_time": bool(ds or n or times or re.search("今天|昨天|昨日|前天|今日", text)),
    }


def offline(text, state, t):
    if text.startswith(("/查询 ", "组合查询 ")):
        spec = json.loads(text.split(" ", 1)[1])
        return Plan(
            intent="custom", start=t, end=t + DAY, query=Query.model_validate(spec.pop("query")), **spec
        )
    if re.search(r"(?i)\b(?:drop|alter|delete|execute|declare)\b|[|;]|\.(show|set|ingest)", text):
        raise Problem("仅支持已登记的业务查询")

    def has(pattern):
        return bool(re.search(pattern, text, re.IGNORECASE))

    line = match(r"(?<![A-Za-z0-9-])((?!(?:DMC|RL|ID)-)[A-Za-z][A-Za-z0-9_]*-\d+)(?![A-Za-z0-9-])", text)
    if not line:
        line = match(r"(?:产线|线名)\s*[=:：]?\s*([a-zA-Z][a-zA-Z0-9 ._()/-]*)", text).strip()
    base = period(text, t)

    def token(key):
        return match("(?:" + key + r")\s*[=：:]?\s*([a-zA-Z0-9_.-]+)", text)

    no = match(r"(?:线号|LineKey)\s*[=：:]?\s*(\d+)", text)
    which = match(r"([ABC])\s*班", text).upper() or match(r"(早班|中班|晚班|白班|夜班)", text)
    h = has("每小时|按小时|逐小时|小时产量|小时趋势|小时明细|小时CT|分时")
    current = has("当前班次|本班|这个班")
    output = (
        "excel"
        if has("导出|下载|生成xlsx")
        else "verify"
        if has("校验|验证完整")
        else "preview"
        if has("预览|明细")
        else "summary"
    )
    chart = next(
        (
            v
            for k, v in [
                ("帕累托|pareto", "pareto"),
                ("排行|排名", "ranking"),
                ("直方|分布图", "histogram"),
                ("子图|分面", "subplots"),
                ("箱线", "boxplot"),
                ("散点", "scatter"),
                ("spc|控制图", "spc"),
                ("趋势|折线|柱状|画图|绘图|曲线|gif|动图", "trend"),
            ]
            if has(k)
        ),
        "",
    )
    gif = has("gif|动图")
    names = re.findall(r'["“「]([^"”」]+)["”」]', text)
    names = names or [
        w.capitalize() for w in re.findall(r"Pressure|Force|Torque|Speed|Current", text, re.IGNORECASE)
    ]
    if not names and (item := token("测试项名称|Name")):
        names = [item]
    follow = (
        not (line or no or base["explicit_time"])
        and has("后续|怎么处理|原因|为什么|谁负责|到期|措施|关闭|怎么解决|第.{1,2}条")
        and bool(state.get("events"))
    )
    table = next((name for name in SCHEMAS if name.lower() in text.lower()), "")
    if has("schema|表结构|字段定义"):
        intent = "schema"
    elif follow:
        intent = "reaction" if "AlertKey" in state["events"][0] else "downtime"
    elif (
        has("excel|工作簿|刚导出|文件")
        and output != "excel"
        or state.get("xlsx")
        and not line
        and (names or has("有哪些测试项|直方|箱线|散点|SPC|子图"))
        and not has("DMC|MES|线号")
    ):
        intent = "excel" if chart else "list_items"
    elif has("DMC|物料UID"):
        intent = "trace"
    elif has("DemoMeasurements|结构数组单表"):
        intent = "struct"
    elif has("工序|StepCode|DemoRuns"):
        intent = "process"
    elif has("测试项|测量值|MES|产品ID"):
        intent = "items"
    elif has("反应极限|质量异常|Reaction\\s*Limit|围堵|RL-"):
        intent = "reaction"
    elif has("损失|停机"):
        intent = "downtime"
    elif has("表计|电表|气表") and not has("消耗|用电|用气"):
        intent = "meters"
    elif has("电能|用电|电耗"):
        intent = "electric"
    elif has("气能|用气|气耗"):
        intent = "gas"
    elif has("能源|能耗"):
        intent = "energy"
    elif has("PPM|报废率"):
        intent = "ppm"
    elif has("UTREL|相对利用率"):
        intent = "utrel"
    elif has("UTabs|绝对利用率"):
        intent = "utabs"
    elif has("节拍|CT"):
        intent = "hour_ct" if h else "live_ct" if has("实时|当前") else "ct"
    elif has("OEE|设备综合效率"):
        intent = (
            "live" if has("实时|当前|现在") or not (base["explicit_time"] or has("历史|趋势")) else "oee"
        )
    elif has("产量|产出|良品"):
        intent = "hourly" if h else "live" if has("实时|现在|当前产量") or current else "production"
    elif has("设备|主数据"):
        intent = "equipment"
    elif has("班次|本班"):
        intent = "shift"
    elif has("线号|线名|映射"):
        intent = "line"
    elif state.get("last") and (
        output != "summary" or chart or which or has("上一|刚才") or base["explicit_time"] or line or no
    ):
        prev = Plan.model_validate(state["last"])
        if output == "excel":
            prev.chart = ""
        if prev.intent == "custom" and (base["explicit_time"] or line or no or which):
            raise Problem("组合查询请在 filters 中指定范围")
        if line or no:
            prev.line, prev.no = line, no
        if base["explicit_time"] or which:
            prev.current_shift = False
        return prev.model_copy(
            update=dict(
                output=output,
                chart=chart or prev.chart,
                gif=gif,
                shift=which or prev.shift,
                **(base if base["explicit_time"] else {}),
            )
        )
    else:
        raise Problem(
            "请说明指标和范围，例如“Demo-1 昨天 A 班产量和 PPM”，或“DMC-001 昨天测试项预览”。", "clarify"
        )
    if intent == "excel" and has("交互"):
        chart = "trend"
    dimension = next(
        (
            v
            for k, v in [
                ("按BU|各BU|BU排行", "BU"),
                ("按成本中心|各成本中心", "DepartmentKey"),
                ("按表号", "MeterKey"),
                ("按工位", "CellCode"),
                ("按工艺", "OperationGroup"),
                ("按子类型", "StopGroup"),
            ]
            if has(k)
        ),
        "",
    )
    if intent in ("electric", "gas", "energy") and has("按产线|各产线"):
        dimension = "AreaLabel"
    if not line and not no and state.get("last") and has("该线|这条线|刚才|同一产线|它的"):
        line = state["last"].get("line", "")
        no = state["last"].get("no", "")
    return Plan(
        intent=intent,
        line=line,
        no=no,
        shift=which,
        current_shift=current,
        grain="hour"
        if h
        else "shift"
        if has("各班|按班")
        else "day"
        if has("按天|每天|每日|日趋势")
        else "",
        dimension=dimension,
        bu=match(r"\b(BU\d+)", text).upper(),
        cost_center=token("成本中心|DepartmentKey"),
        meter=token("表号"),
        station=token("工站|StationKey"),
        process=match(r"(?:工序号?|StepCode)\s*[=:：]?\s*(\d+)", text),
        product=token("产品ID|SerialKey"),
        component=match(r"(DMC-[a-zA-Z0-9_.-]+)", text) or token("DMC码?|物料UID"),
        mapping_only=has("只查映射|对应产品|关联产品") and not has("测试项"),
        output=output,
        chart=chart,
        names=names,
        gif=gif,
        interactive=has("交互"),
        latest=has("最新一次"),
        group_column="VariantKey" if has("VariantKey|按型号") else "StationKey",
        table=table,
        preview=int(match(r"(?:预览|前)\s*(\d+)", text, "20")),
        top_n=int(match(r"top\s*(\d+)", text, "8")),
        event=match(r"(RL-[a-zA-Z0-9_-]+)", text),
        loss_type=match(r"(技术损失|换型损失|计划停机)", text),
        follow=follow,
        index=int(match(r"第\s*(\d+)\s*条", text, "0")),
        **base,
    )


async def plan(text, state, cfg, model):
    t = now()
    if cfg.planner == "offline" or not cfg.deepseek_api_key or text.startswith(("/查询 ", "组合查询 ")):
        p = offline(text, state, t)
    else:
        prompt = (
            "你是制造业查询规划器。只输出符合以下 JSON Schema 的单个 JSON 对象。禁止直接输出 KQL。"
            "时间按北京时间，区间左闭右开，未指定时取今天，explicit_time 表示用户指定过时间。"
            "实时产量和 OEE 用 live，小时产量用 hourly。普通测试项用 items 双表，仅明确单表时用 struct。"
            "复用工作簿作图用 excel，查看测试项清单用 list_items。信息不足时返回 {}。"
            f"当前时间 {t.isoformat()}。上次计划 {json.dumps(state.get('last'), ensure_ascii=False)}。"
            f"指标 {json.dumps(METRICS, ensure_ascii=False)}。表与字段 {json.dumps(SCHEMAS)}。"
            f"JSON Schema {json.dumps(Plan.model_json_schema())}"
        )
        r = await model.post(
            cfg.model_base.rstrip("/") + "/chat/completions",
            headers={"Authorization": "Bearer " + cfg.deepseek_api_key.get_secret_value()},
            json={
                "model": cfg.model_id,
                **({"thinking": {"type": "disabled"}} if cfg.model_id == "deepseek-flash" else {}),
                "messages": [{"role": "system", "content": prompt}, {"role": "user", "content": text}],
                "response_format": {"type": "json_object"},
                "stream": False,
                "max_tokens": 4096,
            },
        )
        r.raise_for_status()
        try:
            p = Plan.model_validate_json(r.json()["choices"][0]["message"]["content"])
        except (ValidationError, ValueError, KeyError, IndexError):
            raise Problem("模型未生成有效计划，请补充产线、日期和指标", "clarify") from None
    if p.start.tzinfo or p.end.tzinfo or p.start >= p.end:
        raise Problem("请提供有效的北京时间范围")
    if p.output == "excel" and p.chart:
        raise Problem("请先导出，随后指定工作簿图表")
    if p.query and p.intent != "custom" or p.intent == "custom" and not p.query:
        raise Problem("查询计划无效")
    if p.gif and p.chart not in ("ranking", "trend"):
        raise Problem("GIF 支持趋势或排行")
    if (
        p.intent == "struct"
        and not re.search("DemoMeasurements|结构数组单表", text, re.IGNORECASE)
        and state.get("last", {}).get("intent") != "struct"
    ):
        raise Problem("单表查询需要明确表名")
    return p
