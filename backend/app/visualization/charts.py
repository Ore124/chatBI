import asyncio
from math import isfinite
from threading import Event, Lock
from uuid import uuid4

import pandas as pd
from jinja2 import Environment, FileSystemLoader, select_autoescape

from ..core.config import BASE, LIMITS, Problem

lock = Lock()
templates = Environment(loader=FileSystemLoader(BASE / "app/templates"), autoescape=select_autoescape())


def spec(result, p, mock):
    if len(result.rows) > LIMITS["chart_rows"]:
        raise Problem("图表超过 50000 行，请缩小范围", "over_limit")
    mode = p.chart
    key = result.value
    if mode not in ("trend", "ranking", "pareto") or not key:
        raise Problem("该结果缺少对应图表所需的字段")
    if mode != "trend" and not result.series:
        raise Problem("请提供排行分类或帕累托分类")
    hourly = result.grain == "hourly"
    values = {}
    observed = set()
    names = set()
    for r in result.rows:
        name = str(r.get(result.series) or key)
        stamp = "" if mode == "pareto" else r.get(result.time, "")
        if stamp:
            stamp = pd.Timestamp(stamp).tz_localize(None).isoformat()
        elif mode == "trend":
            raise Problem("趋势图需要时间字段")
        observed.add(stamp)
        names.add(name)
        v = r.get(key)
        if v is not None:
            try:
                v = float(v)
            except (TypeError, ValueError):
                raise Problem("图中存在非数值记录") from None
            if not isfinite(v):
                v = None
        if mode == "pareto" and (v is None or v < 0):
            raise Problem("帕累托要求完整非负数值")
        if (stamp, name) in values:
            if key not in ("LostDuration", "BadUnits", "Consumption"):
                raise Problem("同一时点存在多条记录，请先分组或缩小筛选范围", "ambiguous")
            last = values[stamp, name]
            v = v + last if v is not None and last is not None else None
        values[stamp, name] = v
    times = sorted(observed)
    if mode != "pareto" and result.grain in ("day", "hour", "month"):
        freq = {"day": "D", "hour": "h", "month": "MS"}[result.grain]
        start = pd.Timestamp(p.start).floor("h" if freq == "h" else "D")
        if (p.end - p.start).days > (2082 if freq == "h" else 50000):
            raise Problem("时间桶过多", "over_limit")
        times = [t.isoformat() for t in pd.date_range(start, p.end, freq=freq, inclusive="left")]
        if not observed.issubset(times):
            raise Problem("数据未对齐时间桶", "incomplete")
    if not times or len(times) * len(names) > LIMITS["plot_points"]:
        raise Problem("图表数据量超限", "over_limit")
    series = [{"name": n, "y": [values.get((x, n)) for x in times]} for n in sorted(names)]
    if mode == "pareto":
        series.sort(key=lambda s: -s["y"][0])
        if sum(s["y"][0] for s in series) <= 0:
            raise Problem("帕累托总量须大于零")
    gaps = [i for i in range(len(times)) if all(s["y"][i] is None for s in series)]
    if len(gaps) == len(times):
        raise Problem("没有可绘制的有效数据", "empty")
    metric = {
        "GoodOutput": "良品产量（件）",
        "Consumption": result.label or "表计消耗量",
        "LostDuration": "停机损失",
        "ObservedOee": "历史 OEE",
        "Value": "测试值",
    }.get(key, key)
    title = " ".join(
        filter(
            None, [p.line, metric, {"trend": "趋势", "ranking": "分时排行", "pareto": "帕累托分析"}[mode]]
        )
    )
    return {
        "title": title,
        "mode": mode,
        "metric": metric,
        "times": times,
        "series": series,
        "gaps": gaps,
        "top": p.top_n,
        "mock": mock,
        "hourly": result.rows if hourly else [],
        "source": result.source,
        "summary": result.text,
        "grain": result.grain,
    }


async def render(root, result, p, cfg):
    stop = Event()
    task = asyncio.create_task(asyncio.to_thread(_render, root, result, p, cfg, stop))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        stop.set()

        def discard(done):
            if not done.cancelled() and not done.exception():
                done.result()[0].unlink(missing_ok=True)

        task.add_done_callback(discard)
        raise


def _render(root, result, p, cfg, stop):
    data = spec(result, p, cfg.mock)
    path = root / (uuid4().hex + (".gif" if p.gif else ".html"))
    if p.gif:
        with lock:
            animate(path, data, stop)
    else:
        page = templates.get_template("chart.html").render(data=data, base=cfg.public_url.rstrip("/"))
        path.write_text(page, encoding="utf8")
    return path, data["title"], len(data["gaps"])


def animate(path, data, stop):
    import numpy as np
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    from PIL import Image

    series = data["series"]
    n = len(data["times"])
    frames = []
    positions = sorted({round(i * (n - 1) / 59) for i in range(60)})
    for i in positions:
        if stop.is_set():
            return
        fig = Figure(figsize=(8, 4), dpi=90, layout="constrained")
        canvas = FigureCanvasAgg(fig)
        ax = fig.subplots()
        ax.set_title(("SIMULATED DATA   /   " if data["mock"] else "") + data["times"][i].replace("T", " "))
        if data["mode"] == "trend":
            for s in series:
                ax.plot(range(i + 1), s["y"][: i + 1], ".-", label=s["name"])
            ax.set_xlim(-0.5, max(n - 1, 0.5))
            ticks = sorted({0, n // 2, n - 1})
            ax.set_xticks(ticks, [data["times"][j][5:16] for j in ticks])
            ax.legend()
        else:
            values = sorted([(s["y"][i], s["name"]) for s in series if s["y"][i] is not None])[
                -data["top"] :
            ]
            ax.barh([v[1] for v in values], [v[0] for v in values], color="#007c80")
        if i in data["gaps"]:
            ax.text(0.5, 0.5, "No data", transform=ax.transAxes)
        canvas.draw()
        frames.append(Image.fromarray(np.asarray(canvas.buffer_rgba())).convert("RGB"))
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=170, loop=0)
