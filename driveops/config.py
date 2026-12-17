"""配置系统：TOML 文件 + 环境变量覆盖。

优先级：内置默认值 < config.toml < 环境变量。

环境变量使用扁平命名（见 ENV_MAP），让部署尽量简单：
    DRIVEOPS_HOST=0.0.0.0 DRIVEOPS_PORT=9000 DRIVEOPS_DATA_DIR=/var/lib/driveops

任何部署相关的值都不硬编码：host、port 与数据目录始终可配置。代码中
不存在绝对路径。
"""

from __future__ import annotations

import os
import secrets
import tomllib
from copy import deepcopy
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

ENV_PREFIX = "DRIVEOPS_"

# 版本更新检查源（GitHub Releases API）。项目自身的发布地址属于项目元数据，
# 仍允许经配置文件 / 环境变量覆盖；置空可禁用更新检查。
DEFAULT_UPDATE_URL = "https://api.github.com/repos/Domiling/DriveOps/releases/latest"

# 环境变量后缀 -> (节, 键, 类型转换)。扁平命名降低运维成本。
ENV_MAP: dict[str, tuple[str, str, Any]] = {
    "HOST": ("server", "host", str),
    "PORT": ("server", "port", int),
    "DATA_DIR": ("paths", "data_dir", str),
    "SECRET_KEY": ("security", "secret_key", str),
    "SESSION_HOURS": ("security", "session_lifetime_hours", int),
    "COOKIE_SECURE": ("security", "cookie_secure", str),
    "TIMEZONE": ("app", "timezone", str),
    "CURRENCY_CODE": ("app", "currency_code", str),
    "CURRENCY_SYMBOL": ("app", "currency_symbol", str),
    "CURRENCY_DECIMALS": ("app", "currency_decimals", int),
    "LOG_LEVEL": ("app", "log_level", str),
    "DOCS_ENABLED": ("app", "docs_enabled", bool),
    "UPDATE_URL": ("app", "update_url", str),
    "UPGRADE_BACKUP_RETENTION": ("backup", "upgrade_retention", int),
}

DEFAULTS: dict[str, dict[str, Any]] = {
    "server": {"host": "127.0.0.1", "port": 8600},
    "paths": {"data_dir": "./data"},
    "security": {"secret_key": "", "session_lifetime_hours": 168, "cookie_secure": "auto"},
    "app": {
        "timezone": "local",
        "currency_code": "CNY",
        "currency_symbol": "¥",
        "currency_decimals": 2,
        "log_level": "info",
        "docs_enabled": True,
        "update_url": DEFAULT_UPDATE_URL,
    },
    "backup": {"upgrade_retention": 3},
}

ALLOWED_KEYS: dict[str, set[str]] = {section: set(section_defaults) for section, section_defaults in DEFAULTS.items()}

VALID_LOG_LEVELS = {"critical", "error", "warning", "info", "debug", "trace"}
VALID_COOKIE_SECURE = {"auto", "true", "false"}


def resolve_timezone(name: str) -> tuple[str, ZoneInfo | None]:
    """把时区配置值解析为 (规范名, tzinfo)。

    - "local"：跟随服务器系统时区（自动识别），tzinfo 为 None；
    - "UTC" / IANA 名称：对应 ZoneInfo。
    未知时区抛 ZoneInfoNotFoundError。
    """
    if name == "local":
        return "local", None
    if name.upper() == "UTC":
        return "UTC", ZoneInfo("UTC")
    return name, ZoneInfo(name)


def _cast_bool(value: object) -> bool:
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _cast(type_: Any, value: object) -> Any:
    if type_ is bool:
        if isinstance(value, bool):
            return value
        return _cast_bool(value)
    if type_ is int:
        return int(value)
    return str(value)


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = deepcopy(base)
    for section, values in override.items():
        if section not in merged:
            raise ValueError(f"unknown config section: [{section}] (allowed: {', '.join(DEFAULTS)})")
        if not isinstance(values, dict):
            raise ValueError(f"config section [{section}] must be a table")
        unknown = set(values) - ALLOWED_KEYS[section]
        if unknown:
            raise ValueError(
                f"unknown config key(s) in [{section}]: {', '.join(sorted(unknown))} "
                f"(allowed: {', '.join(sorted(ALLOWED_KEYS[section]))})"
            )
        merged[section].update(values)
    return merged


def load_values(config_file: str | os.PathLike | None = None) -> tuple[dict[str, Any], str | None]:
    """加载默认值，再叠加配置文件，最后应用环境变量覆盖。"""
    values = deepcopy(DEFAULTS)

    path: Path | None
    if config_file is not None:
        path = Path(config_file)
        if not path.is_file():
            raise FileNotFoundError(f"config file not found: {path}")
    else:
        env_path = os.environ.get("DRIVEOPS_CONFIG")
        if env_path:
            path = Path(env_path)
            if not path.is_file():
                raise FileNotFoundError(f"DRIVEOPS_CONFIG points to a missing file: {env_path}")
        else:
            candidate = Path("config.toml")
            path = candidate if candidate.is_file() else None

    if path is not None:
        with open(path, "rb") as fh:
            file_values = tomllib.load(fh)
        values = _deep_merge(values, file_values)

    for suffix, (section, key, caster) in ENV_MAP.items():
        raw = os.environ.get(ENV_PREFIX + suffix)
        if raw is not None and raw != "":
            try:
                values[section][key] = _cast(caster, raw)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"invalid value for {ENV_PREFIX + suffix}: {raw!r} ({exc})") from None

    return values, (str(path) if path is not None else None)


@dataclass
class Config:
    host: str = "127.0.0.1"
    port: int = 8600
    data_dir: Path = Path("./data")
    secret_key: str = ""
    session_lifetime_hours: int = 168
    cookie_secure: str = "auto"
    timezone: str = "local"
    currency_code: str = "CNY"
    currency_symbol: str = "¥"
    currency_decimals: int = 2
    log_level: str = "info"
    docs_enabled: bool = True
    update_url: str = DEFAULT_UPDATE_URL
    upgrade_backup_retention: int = 3
    config_file: str | None = None
    # 运行时设置覆盖（来自设置页 / 数据库），None 表示未覆盖。
    runtime_timezone: str | None = None

    @classmethod
    def from_values(cls, values: dict[str, Any], config_file: str | None = None) -> "Config":
        cfg = cls(
            host=str(values["server"]["host"]),
            port=int(values["server"]["port"]),
            data_dir=Path(str(values["paths"]["data_dir"])),
            secret_key=str(values["security"]["secret_key"]),
            session_lifetime_hours=int(values["security"]["session_lifetime_hours"]),
            cookie_secure=str(values["security"]["cookie_secure"]).lower(),
            timezone=str(values["app"]["timezone"]),
            currency_code=str(values["app"]["currency_code"]),
            currency_symbol=str(values["app"]["currency_symbol"]),
            currency_decimals=int(values["app"]["currency_decimals"]),
            log_level=str(values["app"]["log_level"]).lower(),
            docs_enabled=bool(values["app"]["docs_enabled"]),
            update_url=str(values["app"]["update_url"]),
            upgrade_backup_retention=int(values["backup"]["upgrade_retention"]),
            config_file=config_file,
        )
        return cfg.finalize()

    def finalize(self) -> "Config":
        """校验全部配置值；问题以 ValueError 带清晰信息抛出。"""
        if not (1 <= self.port <= 65535):
            raise ValueError(f"port out of range: {self.port}")
        if not (1 <= self.session_lifetime_hours <= 24 * 365 * 5):
            raise ValueError(f"session_lifetime_hours out of range: {self.session_lifetime_hours}")
        if self.cookie_secure not in VALID_COOKIE_SECURE:
            raise ValueError(f"cookie_secure must be one of {sorted(VALID_COOKIE_SECURE)}, got: {self.cookie_secure!r}")
        if not (0 <= self.currency_decimals <= 4):
            raise ValueError(f"currency_decimals must be 0-4, got: {self.currency_decimals}")
        if not (1 <= self.upgrade_backup_retention <= 100):
            raise ValueError(
                f"upgrade_backup_retention must be 1-100, got: {self.upgrade_backup_retention}"
            )
        if self.log_level not in VALID_LOG_LEVELS:
            raise ValueError(f"log_level must be one of {sorted(VALID_LOG_LEVELS)}, got: {self.log_level!r}")
        self.data_dir = Path(os.path.expanduser(str(self.data_dir)))
        try:
            _, self._tz = resolve_timezone(self.timezone)
        except ZoneInfoNotFoundError:
            raise ValueError(f"unknown timezone: {self.timezone!r}") from None
        return self

    # --- 运行时设置覆盖 ------------------------------------------------
    def apply_runtime_timezone(self, name: str | None) -> None:
        """应用来自设置页的运行时时区覆盖；None 表示回落到配置文件的值。"""
        effective = name if name is not None else self.timezone
        try:
            _, tz = resolve_timezone(effective)
        except ZoneInfoNotFoundError:
            raise ValueError(f"unknown timezone: {effective!r}") from None
        self._tz = tz
        self.runtime_timezone = name

    @property
    def zone_name(self) -> str:
        """当前生效的时区名；"local" 表示跟随服务器系统时区。"""
        return str(self._tz) if self._tz is not None else "local"

    # --- 派生路径 -------------------------------------------------
    @property
    def db_path(self) -> Path:
        return self.data_dir / "driveops.db"

    # --- 时间 -----------------------------------------------------------
    def now_local(self) -> datetime:
        return datetime.now(self._tz)

    def to_local(self, value: datetime) -> datetime:
        """把任意带时区时间转换为当前生效时区；None 时区（"local"）回落系统本地。"""
        return value.astimezone(self._tz)

    def today_local(self) -> date:
        return self.now_local().date()

    # --- Cookie ---------------------------------------------------------
    def cookie_secure_for(self, request_scheme: str) -> bool:
        if self.cookie_secure == "auto":
            return request_scheme == "https"
        return self.cookie_secure == "true"

    # --- 密钥 ------------------------------------------------------------
    def ensure_secret(self) -> None:
        """使用配置的密钥；否则在数据目录生成并持久化一份。"""
        if self.secret_key:
            return
        self.data_dir.mkdir(parents=True, exist_ok=True)
        secret_file = self.data_dir / "secret.key"
        if secret_file.is_file():
            self.secret_key = secret_file.read_text(encoding="utf-8").strip()
        if not self.secret_key:
            self.secret_key = secrets.token_urlsafe(48)
            secret_file.write_text(self.secret_key, encoding="utf-8")
            try:
                secret_file.chmod(0o600)
            except OSError:
                pass  # 不支持 POSIX 权限位的文件系统上尽力而为


def load_config(config_file: str | os.PathLike | None = None) -> Config:
    values, used_file = load_values(config_file)
    return Config.from_values(values, used_file)
