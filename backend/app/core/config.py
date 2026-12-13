from datetime import datetime
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

import yaml
from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE = Path(__file__).resolve().parents[2]
TZ = ZoneInfo("Asia/Shanghai")


def now():
    return datetime.now(TZ).replace(tzinfo=None, microsecond=0)


def load(path):
    return yaml.safe_load((BASE / "config" / path).read_text(encoding="utf-8"))


METRICS = load("metrics/catalog.yaml")
SCHEMAS = load("schemas/tables.yaml")
POLICY = load("policies/access.yaml")
LIMITS = POLICY["limits"]
API = load("routes/api.yaml")
MES = {name for name, schema in SCHEMAS.items() if schema.get("utc")}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_ignore_empty=True)
    pipe_secret: SecretStr
    public_url: str = API["public_url"]
    portal_url: str = ""
    data_dir: Path = Path(".data")
    data_mode: Literal["mock", "live"] = "mock"
    routes_file: str = ""
    ca_file: str = ""
    planner: Literal["auto", "offline", "model"] = "auto"
    model_base: str = API["model_base"]
    model_id: str = API["model_id"]
    deepseek_api_key: SecretStr = SecretStr("")
    warehouse_user: str = ""
    warehouse_password: SecretStr = SecretStr("")
    catalog_account: SecretStr = SecretStr("")

    @model_validator(mode="after")
    def validate_environment(self):
        if len(self.pipe_secret.get_secret_value()) < 32:
            raise ValueError("PIPE_SECRET 至少 32 字符")
        if self.data_mode == "live" and not all(
            (
                self.routes_file,
                self.warehouse_user,
                self.warehouse_password,
                self.catalog_account,
                self.portal_url,
            )
        ):
            raise ValueError("内网模式需要显式提供路由、凭据和门户地址")
        if self.planner == "model" and not self.deepseek_api_key:
            raise ValueError("未设置模型密钥")
        return self

    @property
    def mock(self):
        return self.data_mode == "mock"


class Problem(Exception):
    def __init__(self, message, code="invalid_input"):
        super().__init__(message)
        self.code = code
