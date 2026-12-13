import secrets

import httpx
from fastapi import HTTPException

from ..core.config import POLICY, Problem


def authorize(role, operation):
    if operation not in POLICY["roles"].get(role, []):
        raise Problem("当前用户没有此操作权限", "denied")


def check_pipe(cfg, header):
    if not secrets.compare_digest(
        header.encode(), ("Bearer " + cfg.pipe_secret.get_secret_value()).encode()
    ):
        raise HTTPException(401, "服务认证失败")


async def owner(request, cfg):
    if cfg.portal_url:
        token = request.cookies.get("token")
        if not token:
            raise HTTPException(401)
        try:
            r = await request.app.state.portal.get(
                cfg.portal_url.rstrip("/") + "/api/v1/auths/",
                headers={"Authorization": "Bearer " + token},
                timeout=5,
            )
            r.raise_for_status()
            user = r.json()
            authorize(user["role"], "query")
            return user["id"]
        except (httpx.HTTPError, ValueError, KeyError, TypeError, Problem):
            raise HTTPException(403, "无法验证门户会话") from None
    check_pipe(cfg, request.headers.get("authorization", ""))
    return request.headers.get("x-chatbi-user", "")
