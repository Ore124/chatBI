import asyncio
import hashlib
import re
import ssl
import time
from contextvars import ContextVar
from pathlib import Path

import httpx

from ..core.config import API, LIMITS, SCHEMAS, Problem, load
from ..query.compiler import compile_query

trace = ContextVar("audit", default=None)


class Gateway:
    def __init__(self, cfg, transport=None):
        self.cfg = cfg
        self.routes = load("routes/mock.yaml" if cfg.mock else Path(cfg.routes_file).resolve())
        if cfg.mock and transport is None:
            from mock_server.main import app

            transport = httpx.ASGITransport(app=app)
        self.http = httpx.AsyncClient(
            transport=transport,
            trust_env=False,
            timeout=30,
            verify=ssl.create_default_context(cafile=cfg.ca_file or None),
        )
        self.token = None
        self.expires = 0
        self.lock = asyncio.Lock()
        self.pool = asyncio.Semaphore(LIMITS["andon_connections"])
        self.cache = {}

    async def login(self, invalid=None):
        async with self.lock:
            if self.token and self.expires > time.monotonic() and invalid != self.token:
                return self.token
            r = await self.http.post(
                self.routes["base"] + API["login"],
                json={
                    "username": self.cfg.warehouse_user if not self.cfg.mock else "mock",
                    "password": self.cfg.warehouse_password.get_secret_value() if not self.cfg.mock else "",
                },
            )
            if not r.is_success or not r.headers.get("x-demo-session"):
                raise Problem("中台鉴权失败", "auth")
            self.token = r.headers["x-demo-session"]
            self.expires = time.monotonic() + 115 * 60
            return self.token

    async def warehouse(self, api, body=None, suffix=""):
        if api == "apply" and not self.cfg.mock:
            raise Problem("真实申请已关闭", "denied")
        token = await self.login()
        for attempt in range(2):
            r = await self.http.request(
                "GET" if body is None else "POST",
                self.routes["base"] + API[api] + suffix,
                json=body,
                headers={"Authorization": "Bearer " + token, "x-demo-session": token},
            )
            if r.status_code != 401:
                break
            if attempt or api == "apply":
                raise Problem("中台鉴权失败", "auth")
            token = await self.login(token)
        return unpack(r)

    async def checked_rows(self, q, operation="rows", **params):
        """独立验证分组数量，原始输入行数不能代替分组计数。"""
        totals = await self.execute(q, operation, output_count=True, **params)
        if len(totals) != 1 or type(n := totals[0].get("Total")) is not int or n < 0:
            raise Problem("服务端分组计数无效", "incomplete")
        rows = await self.execute(q, operation, **params)
        if len(rows) != n:
            raise Problem(f"服务端计数 {n}，实际收到 {len(rows)} 个分组", "incomplete")
        return rows

    async def execute(self, q, operation="rows", limit=0, output_count=False, **params):
        kql = compile_query(q, operation, limit, **params)
        if output_count:
            kql += " | summarize Total=count()"
        fingerprint = hashlib.sha256(kql.encode()).hexdigest()[:20]
        started = time.monotonic()
        status = "error"
        counts = {}
        try:
            body = {"kql": kql}
            if self.cfg.mock:
                body["mock_plan"] = {
                    "query": q.model_dump(),
                    "operation": operation,
                    "limit": limit,
                    "params": params,
                    "output_count": output_count,
                }
            data = await self.warehouse("query", body)
            if isinstance(data, dict):
                data = data.get("rows", data.get("Rows", data.get("data")))
            if not isinstance(data, list) or not all(isinstance(r, dict) for r in data):
                raise Problem("查询响应结构异常", "error")
            if operation == "rows" and not output_count:
                allowed = set(
                    q.group + ["Metric"] if q.aggregate else q.columns or SCHEMAS[q.table]["fields"]
                )
                if any(row.keys() - allowed for row in data):
                    raise Problem("返回列超出登记范围，已拦截结果", "incomplete")
            counts["rows"] = len(data)
            if (operation == "count" or output_count) and data:
                counts["total"] = data[0].get("Total")
            status = "ok"
            return data
        except Problem as e:
            status = e.code
            raise
        finally:
            if log := trace.get():
                log(operation, q.table, fingerprint, counts, (time.monotonic() - started) * 1000, status)

    async def catalog(self, kind, field, value, page, size):
        payload = {
            "account": "mock" if self.cfg.mock else self.cfg.catalog_account.get_secret_value(),
            "resource": API[kind],
            "pageIndex": page,
            "pageSize": size,
            "column": ["DisplayLine", "LineNumber"] if kind == "lines" else [],
            "criteria": [{"operator": "", "comparison": "=", "field": field, "term": value}],
        }
        data = unpack(await self.http.post(self.routes["catalog"], json=payload))
        if isinstance(data, dict):
            data = data.get("records", data.get("rows", data.get("list")))
        if not isinstance(data, list) or any(
            str(r.get(field, "")).casefold() != value.casefold() for r in data
        ):
            raise Problem("主数据响应与查询条件不符", "incomplete")
        return data

    async def realtime(self, line, no, stamp=None):
        hosts = next((v for k, v in self.routes["hosts"].items() if k.casefold() == line.casefold()), [])
        if not hosts or not re.fullmatch(r"[0-9]{1,12}", no):
            raise Problem("未配置实时主机或线号无效")
        params = {"lineKey": no.zfill(12)}
        if stamp:
            params["sampleAt"] = stamp
        empty = False
        async with self.pool:
            for host in hosts:
                try:
                    r = await self.http.get(host + API["andon" if stamp else "utilization"], params=params)
                    if not r.is_success:
                        continue
                    data = r.json() if r.content else None
                    if isinstance(data, dict) and "data" in data:
                        data = data["data"]
                    if data in (None, [], {}):
                        empty = True
                    elif isinstance(data, dict):
                        return data
                except (httpx.HTTPError, ValueError):
                    continue
        raise Problem("实时接口未返回数据" if empty else "实时接口不可用", "empty" if empty else "error")


def unpack(r):
    if r.status_code == 204:
        raise Problem("接口无数据", "empty")
    try:
        payload = r.json()
    except ValueError:
        raise Problem("上游未返回有效 JSON", "error") from None
    if isinstance(payload, dict):
        msg = str(payload.get("message", ""))
        if payload.get("truncated") or re.search(
            "超限|exceeded|too large|too many|truncat", msg, re.IGNORECASE
        ):
            raise Problem("查询超限，请缩小时间范围", "over_limit")
        if (
            payload.get("code", 200) not in (0, 200, "0", "200")
            or payload.get("success") is False
            or re.search("失败|error|fail|invalid|exception|timeout", msg, re.IGNORECASE)
        ):
            raise Problem("上游查询失败", "error")
    if not r.is_success:
        raise Problem("上游请求失败", "error")
    return payload.get("data", payload) if isinstance(payload, dict) else payload
