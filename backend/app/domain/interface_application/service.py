import hashlib
import json
import uuid

from ...core.config import Problem
from ...query.compiler import Query, validate
from ..result import Result


def draft(q):
    fields = validate(q)
    if q.table != "DemoMeasurements" or q.aggregate or not q.filters:
        raise Problem("仅支持已验证的 DemoMeasurements 单表查询")
    args = []
    declarations = []
    conditions = []
    for f in q.filters:
        if f.op not in ("==", ">=", "<") or f.field not in fields:
            raise Problem("暂不支持该条件参数化")
        typ = fields[f.field]
        name = {"==": "p_", ">=": "start_", "<": "end_"}[f.op] + f.field
        if name in [a["name"] for a in args]:
            raise Problem("存在重复参数")
        condition = f" and {f.field} {f.op} {name} "
        declarations.append(f"{name}:{typ}")
        conditions.append(condition)
        args.append(
            {
                "name": name,
                "paramType": typ,
                "condition": condition,
                "isArray": False,
                "enabled": True,
                "isRequired": True,
                "requiresValue": True,
            }
        )
    cols = q.columns or list(fields)
    schema = {c: fields[c] for c in cols}
    kql = (
        "declare query_parameters(" + ",".join(declarations) + "); (DemoMeasurements"
        " | extend MeasuredAt=datetime_add('hour',8,MeasuredAt) | where 1==1"
        + "".join(conditions)
        + ") | project "
        + ", ".join(cols)
    )
    return {
        "description": "MES 测试项条件查询（北京时间）",
        "service": "MES",
        "method": "get",
        "frequency": 2,
        "dataset": "DemoPlant",
        "sizeClass": 2,
        "status": 1,
        "remark": "ChatBI 模拟申请",
        "templateQuery": kql,
        "requests": args,
        "response": json.dumps({"code": 200, "message": "success", "data": [schema]}),
    }


async def application(gw, store, key, state, confirm=False):
    if not gw.cfg.mock:
        raise Problem("首期关闭真实写操作", "denied")
    if not state.get("verified"):
        raise Problem("请先完成有数据的 DemoMeasurements 单表查询")
    record = state.pop("draft", None)
    payload = draft(Query.model_validate(state["verified"]))
    digest = hashlib.sha256(json.dumps(state["verified"], sort_keys=True).encode()).hexdigest()
    if not confirm:
        state["draft"] = {"id": uuid.uuid4().hex, "digest": digest}
        return Result(
            "模拟申请草稿，过滤时间采用北京时间。核对后回复「确认申请」提交一次。\n\n```kusto\n"
            + payload["templateQuery"]
            + "\n```\n\n返回字段类型 "
            + payload["response"],
            source="WAREHOUSE Plugin",
        )
    if not record or record["digest"] != digest or not store.claim(key, record["id"]):
        raise Problem("没有可确认的新草稿，未提交", "denied")
    result = await gw.warehouse("apply", payload)
    store.finish(key, record["id"], "submitted")
    return Result(f"模拟申请已提交，编号 {result['id']}", source="WAREHOUSE Plugin")
