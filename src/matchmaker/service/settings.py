"""服务的设置，只从环境变量读。密钥和数据库密码不写进仓库。"""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field
from datetime import time
from pathlib import Path


def _env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip() == "1"


@dataclass(frozen=True)
class Settings:
    database_url: str = "sqlite+pysqlite:///:memory:"
    photo_dir: Path = Path("var/photos")
    # 照片链接的签名密钥。没配时每次启动随机生成（链接在重启后失效），只适合开发
    signing_key: bytes = field(default_factory=lambda: secrets.token_bytes(32))
    dev_login: bool = False                    # MATCHWELL_DEV_LOGIN=1 时验证码固定为 000000
    cors_origins: tuple[str, ...] = ()
    daily_matching_time: time = time(10, 0)    # 上海时间，过了这个时刻才跑当天的每日匹配
    session_days: int = 30

    @classmethod
    def from_env(cls) -> "Settings":
        key = os.environ.get("MATCHWELL_SIGNING_KEY", "")
        hh, mm = os.environ.get("MATCHWELL_DAILY_MATCHING_TIME", "10:00").split(":")
        return cls(
            database_url=os.environ.get("MATCHWELL_DATABASE_URL", cls.database_url),
            photo_dir=Path(os.environ.get("MATCHWELL_PHOTO_DIR", str(cls.photo_dir))),
            signing_key=key.encode("utf-8") if key else secrets.token_bytes(32),
            dev_login=_env_flag("MATCHWELL_DEV_LOGIN"),
            cors_origins=tuple(o.strip() for o in os.environ.get("MATCHWELL_CORS_ORIGINS", "").split(",")
                               if o.strip()),
            daily_matching_time=time(int(hh), int(mm)),
        )
