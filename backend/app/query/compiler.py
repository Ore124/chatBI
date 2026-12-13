"""Only typed plans reach the compiler. Joins are registered business operations."""

import json
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ..core.config import METRICS, SCHEMAS, Problem


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Filter(Strict):
    field: str
    op: Literal["==", "=~", "contains", ">=", "<", "in"] = "=="
    value: str | int | float | list[str]


class Query(Strict):
    table: str
    filters: list[Filter] = Field(default_factory=list, max_length=24)
    columns: list[str] = Field(default_factory=list, max_length=64)
    group: list[str] = Field(default_factory=list, max_length=6)
    aggregate: Literal["", "count", "sum", "avg", "min", "max"] = ""
    value: str = ""
    order: str = ""
    descending: bool = False


def literal(value, typ):
    if isinstance(value, list):
        if not 1 <= len(value) <= 500:
            raise Problem("筛选值数量超限")
        return "(" + ",".join(literal(v, typ) for v in value) + ")"
    if typ == "datetime":
        return f"datetime({datetime.fromisoformat(str(value)).isoformat()})"
    if typ in ("int", "long"):
        return str(int(str(value)))
    if typ == "real":
        return json.dumps(float(value), allow_nan=False)
    return json.dumps(str(value), ensure_ascii=False)


def condition(f, fields):
    if f.field not in fields or (f.op == "in") != isinstance(f.value, list):
        raise Problem("未登记字段或筛选条件不正确")
    return f"{f.field} {f.op} {literal(f.value, fields[f.field])}"


def validate(q):
    if q.table not in SCHEMAS:
        raise Problem("查询表未登记")
    fields = SCHEMAS[q.table]["fields"]
    if any(x not in fields for x in q.columns + q.group) or (q.value and q.value not in fields):
        raise Problem("查询字段未登记")
    if len(set(q.columns)) != len(q.columns) or len(set(q.group)) != len(q.group):
        raise Problem("列名必须唯一")
    if q.aggregate and q.columns or q.group and not q.aggregate:
        raise Problem("聚合与明细字段不能混用")
    if q.aggregate not in ("", "count") and fields.get(q.value) not in ("int", "long", "real"):
        raise Problem("聚合需要数值字段")
    visible = (q.group + ["Metric"]) if q.aggregate else (q.columns or list(fields))
    if q.order and q.order not in visible:
        raise Problem("排序字段未登记")
    return fields


def compile_query(q, operation="rows", limit=0, **params):
    fields = validate(q)
    if operation == "schema":
        db = SCHEMAS[q.table]["db"]
        return f".show database {db} schema | where TableName == '{q.table}' and isnotempty(ColumnName) | project ColumnName, ColumnType, DocString, TableName"
    base = q.table + "".join(" | where " + condition(f, fields) for f in q.filters)
    if operation == "count":
        return base + " | summarize Total=count()"
    if operation == "check_reports":
        return (
            base
            + " | summarize SourceRows=count(), Unversioned=countif(isempty(ReportKey) or isnull(Revision))"
        )
    if operation == "reports":
        dims = "AcceptedCount, TeamKey, TeamLabel, TeamStart, TeamEnd"
        return (
            base + f" | summarize arg_max(UpdatedAt, {dims}) by WorkDate, WorkLine, ReportKey, Revision"
            f" | summarize arg_max(Revision, {dims}) by WorkDate, WorkLine, ReportKey"
            " | summarize GoodOutput=sum(AcceptedCount), Reports=count(), MissingValue=countif(isnull(AcceptedCount))"
            " by WorkLine, WorkDate, TeamKey, TeamLabel, TeamStart, TeamEnd | order by TeamStart asc"
        )
    if operation == "scrap":
        line = literal(params["line"], "string")
        date = literal(params["start"], "datetime")
        return (
            "database('DemoQuality').DemoShiftLookup"
            f" | where ShiftStartsAt == {date} and isnotempty(ShiftRef) | distinct ShiftRef, ShiftStartsAt"
            " | join kind=inner (database('DemoQuality').DemoRejects"
            f" | where WorkLine == {line} and RejectType in ('成品','半成品') | project ShiftRef,RejectCount) on ShiftRef"
            " | summarize SourceRows=count(), Scrap=sum(RejectCount), MissingScrap=countif(isnull(RejectCount)) by ShiftRef, ShiftStartsAt"
        )
    if operation == "process":
        return base + " | summarize Total=count(), OK=countif(Result == 1), NOK=countif(Result != 1)"
    if operation == "energy":
        return energy(base, **params)
    if operation != "rows":
        raise Problem("不支持的操作")
    if q.aggregate:
        base += f" | summarize Metric={q.aggregate}({'' if q.aggregate == 'count' else q.value})"
        if q.group:
            base += " by " + ", ".join(q.group)
    else:
        # Never widen the API response when an upstream table gains new columns.
        base += " | project " + ", ".join(q.columns or fields)
    if q.order:
        base += " | order by " + q.order + (" desc" if q.descending else " asc")
    if limit:
        if not 1 <= int(limit) <= 100:
            raise Problem("预览上限 100 行")
        base += " | take " + str(int(limit))
    return base


def energy(base, start, end, grain, dimension, filters):
    period = {"day": "1d", "hour": "1h"}[grain]
    if dimension not in ("AreaLabel", "BU", "DepartmentKey", "MeterKey"):
        raise Problem("不支持该能耗维度")
    board = METRICS["meters"]["table"]
    where = "".join(
        " | where " + condition(Filter.model_validate(f), SCHEMAS[board]["fields"]) for f in filters
    )
    mapping = (
        board + where + " | distinct MeterKey, ScaleFactor, AreaLabel, BU, DepartmentKey"
        " | summarize Variants=count(), Ratio=take_any(todouble(ScaleFactor)), AreaLabel=take_any(AreaLabel), BU=take_any(BU), DepartmentKey=take_any(DepartmentKey) by MeterKey"
    )
    return (
        base + " | extend newDate=Date + Time"
        f" | where newDate >= {literal(start, 'datetime')} and newDate < {literal(end, 'datetime')}"
        f" | summarize Hi=max(Value), Lo=min(Value), Samples=count() by Bucket=bin(newDate,{period}), MeterKey"
        f" | join kind={'inner' if filters else 'leftouter'} ({mapping}) on MeterKey"
        " | extend Invalid=isnull(Ratio) or not(isfinite(Ratio)) or Variants != 1 or Samples < 2 or isnull(Hi) or isnull(Lo)"
        " | summarize Consumption=sumif((Hi-Lo)*Ratio,not(Invalid)), InvalidMeters=countif(Invalid)"
        f" by Bucket, {dimension} | order by Bucket asc"
    )
