from functools import lru_cache
from ipaddress import ip_address
from pathlib import Path
from typing import Annotated

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ALL_RBOOK_", env_file=".env", extra="ignore")

    data_dir: Path = Path("./data")
    database_path: Path = Path("./data/all-rbook.sqlite3")
    profile_dir: Path = Path("./data/browser_profiles")
    media_dir: Path = Path("./data/media")
    headless: bool = False
    host: str = "127.0.0.1"
    port: int = 8765
    api_token: str = ""
    allowed_hosts: Annotated[list[str], NoDecode] = ["localhost", "127.0.0.1"]
    actions_per_minute: int = 6
    autostart_browser: bool = False

    @field_validator("allowed_hosts", mode="before")
    @classmethod
    def split_allowed_hosts(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @model_validator(mode="after")
    def require_token_for_remote_listener(self) -> "Settings":
        host = self.host.strip().lower().strip("[]")
        if host != "localhost":
            try:
                is_loopback = ip_address(host).is_loopback
            except ValueError:
                is_loopback = False
            if not is_loopback and not self.api_token.strip():
                raise ValueError(
                    "ALL_RBOOK_API_TOKEN is required when ALL_RBOOK_HOST is not a loopback address."
                )
        return self

    def prepare_directories(self) -> None:
        self.data_dir.expanduser().resolve().mkdir(parents=True, exist_ok=True)
        self.database_path.expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)
        self.profile_dir.expanduser().resolve().mkdir(parents=True, exist_ok=True)
        self.media_dir.expanduser().resolve().mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


__all__ = ["Settings", "get_settings"]
