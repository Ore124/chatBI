import json
import uuid

import pytest
from backend.app.core.config import Settings
from backend.app.main import create_app
from fastapi.testclient import TestClient
from mock_server.main import app as mocks


@pytest.fixture
def client(tmp_path):
    cfg = Settings(
        _env_file=None,
        pipe_secret=uuid.uuid4().hex,
        planner="offline",
        data_mode="mock",
        portal_url="",
        data_dir=tmp_path,
    )
    mocks.state.fault = ""
    with TestClient(create_app(cfg)) as c:
        c.headers.update({"Authorization": "Bearer " + cfg.pipe_secret.get_secret_value()})
        yield c
    mocks.state.fault = ""


@pytest.fixture
def ask(client):
    def send(text, uid="a", chat="main", role="user"):
        r = client.post(
            "/api/v1/chat/stream",
            json={
                "chat_id": chat,
                "message_id": uuid.uuid4().hex,
                "user": {"id": uid, "role": role},
                "messages": [{"role": "user", "content": text}],
            },
        )
        assert r.status_code == 200
        events = [
            (b.splitlines()[0][7:], json.loads(b.splitlines()[1][6:]))
            for b in r.text.strip().split("\n\n")
            if b.startswith("event:")
        ]
        assert events[-1][0] == "done" and len({d["request_id"] for _, d in events}) == 1
        return (
            events[-1][1]["status"],
            "".join(d.get("text", d.get("message", "")) for _, d in events),
            [d for k, d in events if k in ("chart", "artifact")],
        )

    return send
