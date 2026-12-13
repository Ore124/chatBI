from dataclasses import dataclass, field
from datetime import timedelta

from ..core.config import METRICS, Problem
from ..query.compiler import Filter, Query


@dataclass
class Result:
    text: str
    rows: list = field(default_factory=list)
    time: str = ""
    value: str = ""
    series: str = ""
    grain: str = ""
    counts: dict = field(default_factory=dict)
    status: str = "ok"
    source: str = ""
    verified: Query | None = None
    label: str = ""


def eq(field, value):
    return Filter(field=field, value=value)


def window(name, start, end, utc=False):
    offset = timedelta(hours=8 if utc else 0)
    return [
        Filter(field=name, op=op, value=(value - offset).isoformat())
        for op, value in ((">=", start), ("<", end))
    ]


def base_query(p):
    m = METRICS[p.intent]
    filters = window(m["time"], p.start, p.end) if "time" in m else []
    if p.line:
        filters.append(eq(m["line"], p.line))
    if p.shift and "time" in m:
        filters.append(eq("TeamKey" if p.shift in ("A", "B", "C") else "TeamLabel", p.shift))
    return Query(table=m["table"], filters=filters, order=m.get("time", ""))


def require(rows):
    if not rows:
        raise Problem("指定范围未查到数据", "empty")
    return rows
