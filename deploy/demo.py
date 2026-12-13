"""Register this Pipe only in the loopback Compose demo. Never target an existing portal."""

import json
import secrets
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
URL = "http://127.0.0.1:8096"
ACCOUNT = ROOT / ".data" / "demo-admin.json"
USER = ROOT / ".data" / "demo-user.json"


def install():
    with httpx.Client(base_url=URL, trust_env=False, timeout=45) as c:
        for attempt in range(60):
            try:
                config = c.get("/api/config", timeout=4).raise_for_status().json()
                break
            except httpx.HTTPError:
                if attempt == 59:
                    raise SystemExit(
                        "演示门户未就绪，请检查 docker compose --profile demo logs portal"
                    ) from None
                time.sleep(2)
        if config.get("version") != "0.14.0":
            raise SystemExit("请使用本项目的独立演示门户")
        if config.get("onboarding") and not ACCOUNT.exists():
            ACCOUNT.parent.mkdir(exist_ok=True)
            with ACCOUNT.open("x", encoding="utf8") as f:
                json.dump(
                    {
                        "name": "ChatBI Demo",
                        "email": "demo@chatbi.example.com",
                        "password": "Cb!7" + secrets.token_urlsafe(24),
                    },
                    f,
                )
        if not ACCOUNT.exists():
            raise SystemExit("已有门户，拒绝自动修改")
        account = json.loads(ACCOUNT.read_text(encoding="utf8"))
        action = "signup" if config.get("onboarding") else "signin"
        r = c.post("/api/v1/auths/" + action, json=account)
        r.raise_for_status()
        c.headers["Authorization"] = "Bearer " + r.json()["token"]
        base = "/api/v1/functions"
        installed = c.get(base + "/").raise_for_status().json()
        form = {
            "id": "chatbi",
            "name": "制造业 ChatBI",
            "meta": {"description": "本地制造业演示"},
            "content": (ROOT / "openwebui/chatbi_pipe.py").read_text(encoding="utf8"),
        }
        route = (
            "/id/chatbi/update"
            if any(f["id"] == "chatbi" for f in installed)
            else "/create"
        )
        r = c.post(base + route, json=form)
        r.raise_for_status()
        fn = c.get(base + "/id/chatbi").raise_for_status().json()
        if not fn["is_active"]:
            c.post(base + "/id/chatbi/toggle").raise_for_status()
        if not USER.exists():
            user = {
                "name": "ChatBI Test",
                "email": "user@chatbi.example.com",
                "password": "Cb!5" + secrets.token_urlsafe(24),
                "role": "user",
            }
            c.post("/api/v1/auths/add", json=user).raise_for_status()
            USER.write_text(json.dumps(user), encoding="utf8")
        with httpx.Client(base_url=URL, trust_env=False) as normal:
            login = (
                normal.post(
                    "/api/v1/auths/signin",
                    json=json.loads(USER.read_text(encoding="utf8")),
                )
                .raise_for_status()
                .json()
            )
            normal.headers["Authorization"] = "Bearer " + login["token"]
            models = "/api/v1/models"
            if not any(
                m["id"] == "chatbi"
                for m in normal.get("/api/models").raise_for_status().json()["data"]
            ):
                c.post(
                    models + "/create",
                    json={
                        "id": "chatbi",
                        "name": "制造业 ChatBI",
                        "params": {},
                        "meta": {},
                        "access_grants": [
                            {
                                "principal_type": "user",
                                "principal_id": login["id"],
                                "permission": "read",
                            }
                        ],
                    },
                ).raise_for_status()
            assert any(
                m["id"] == "chatbi"
                for m in normal.get("/api/models").raise_for_status().json()["data"]
            )
        print(
            "已安装制造业 ChatBI。演示账号见 .data/demo-user.json，管理员见 .data/demo-admin.json"
        )


if __name__ == "__main__":
    install()
