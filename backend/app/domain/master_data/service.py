from urllib.parse import quote

from ...core.config import Problem


async def master(gw, line, no="", equipment=False):
    if not line and not no:
        raise Problem("请提供产线名称或线号")
    field = "DisplayLine" if line else "LineNumber"
    size = 1000 if equipment else 200
    rows = []
    for page in range(1, 101):
        part = await gw.catalog("equipment" if equipment else "lines", field, line or no, page, size)
        if part and part == rows[-len(part) :]:
            raise Problem("主数据分页未前进", "incomplete")
        rows.extend(part)
        if len(part) < size:
            break
    else:
        raise Problem("主数据分页超限", "over_limit")
    if not rows:
        raise Problem("未查到设备或线号映射", "empty")
    return rows


async def resolve(gw, line, no):
    if no and not no.isdigit():
        raise Problem("线号格式错误")
    rows = await master(gw, line, no)
    hits = {
        (str(r["DisplayLine"]), str(r["LineNumber"]))
        for r in rows
        if r.get("LineNumber") and (not no or str(r["LineNumber"]) == no)
    }
    if len(hits) != 1:
        raise Problem("线名和线号未唯一匹配，请同时指定两者", "ambiguous")
    return hits.pop()


async def shift(gw, no):
    if not no.isdigit():
        raise Problem("需要有效线号")
    data = await gw.warehouse("shift", suffix=quote(no, safe=""))
    if not isinstance(data, dict) or not data.get("opensAt") or not data.get("closesAt"):
        raise Problem("无法确认班次窗口", "incomplete")
    return data
