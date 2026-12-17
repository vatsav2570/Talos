"""Application settings (environment > .env > configs/default.yaml > defaults)."""

from __future__ import annotations

from functools import lru_cache
from typing import Any, Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    YamlConfigSettingsSource,
)

from .utils.logging import register_secret
from .utils.platform import app_data_dir, env_file_path, resource_path


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(env_file_path()),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        populate_by_name=True,
    )

    # --- LLM provider mode ------------------------------------------------
    llm_mode: Literal["online", "offline"] = "online"

    # --- Azure OpenAI (online) --------------------------------------------
    azure_openai_endpoint: str = ""
    azure_openai_api_key: SecretStr = SecretStr("")
    azure_openai_deployment: str = ""
    azure_openai_api_mode: Literal["responses", "chat"] = "responses"
    azure_openai_api_version: str = ""
    azure_openai_vision_deployment: str = ""

    # --- Ollama (offline) -------------------------------------------------
    ollama_base_url: str = ""
    ollama_model: str = ""

    # --- Limits -----------------------------------------------------------
    max_agent_steps: int = Field(40, ge=1, le=500)
    max_task_duration_seconds: int = Field(600, ge=10)
    llm_timeout_seconds: float = Field(60, ge=1)
    max_llm_retries: int = Field(3, ge=0, le=10)
    max_llm_calls: int = Field(150, ge=1)
    max_action_retries: int = Field(3, ge=0, le=10)
    max_repeated_actions: int = Field(3, ge=2, le=10)

    # --- Visible cursor behaviour ----------------------------------------
    cursor_movement_duration: float = Field(0.8, ge=0.05, le=10)
    action_preview_delay: float = Field(0.5, ge=0, le=10)
    post_action_delay: float = Field(0.4, ge=0, le=10)

    # --- Perception / safety ---------------------------------------------
    grounding_mode: Literal["hybrid", "uia_only", "vision_only"] = "hybrid"
    enable_omniparser: bool = False
    omniparser_path: str = ""
    save_screenshots: bool = False
    enable_confirmations: bool = True
    enable_mcp_server: bool = False
    use_set_of_mark: bool = True
    screenshot_max_side: int = Field(1568, ge=320, le=4096)
    verify_completion: bool = True
    restrict_to_active_window: bool = False

    emergency_stop_hotkey: str = "ctrl+alt+esc"
    pause_hotkey: str = "ctrl+alt+p"

    history_retention_days: int = Field(90, ge=0)
    data_dir: str = ""
    log_level: str = "INFO"

    @field_validator("llm_mode", mode="before")
    @classmethod
    def _normalise_llm_mode(cls, value: Any) -> Any:
        if isinstance(value, str):
            lowered = value.strip().lower()
            if lowered in {"online", "azure", "cloud"}:
                return "online"
            if lowered in {"offline", "ollama", "local"}:
                return "offline"
        return value

    @field_validator("azure_openai_api_mode", mode="before")
    @classmethod
    def _normalise_mode(cls, value: Any) -> Any:
        if isinstance(value, str):
            lowered = value.strip().lower()
            if lowered in {"chat", "chat_completions", "chat-completions", "completions"}:
                return "chat"
            if lowered in {"", "responses", "response"}:
                return "responses"
        return value

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        sources: list[PydanticBaseSettingsSource] = [init_settings, env_settings, dotenv_settings]
        yaml_path = resource_path("configs", "default.yaml")
        if yaml_path.exists():
            sources.append(YamlConfigSettingsSource(settings_cls, yaml_file=yaml_path))
        sources.append(file_secret_settings)
        return tuple(sources)

    # --- Convenience ------------------------------------------------------
    @property
    def data_path(self):
        return app_data_dir(self.data_dir)

    @property
    def database_path(self):
        return self.data_path / "desktop_agent.sqlite3"

    @property
    def log_path(self):
        return self.data_path / "logs"

    @property
    def api_key(self) -> str:
        return self.azure_openai_api_key.get_secret_value()

    @property
    def azure_configured(self) -> bool:
        return bool(self.azure_openai_endpoint and self.api_key and self.azure_openai_deployment)

    @property
    def ollama_configured(self) -> bool:
        return bool(self.ollama_base_url.strip() and self.ollama_model.strip())

    @property
    def llm_configured(self) -> bool:
        return self.ollama_configured if self.llm_mode == "offline" else self.azure_configured

    @property
    def recursion_limit(self) -> int:
        # One desktop action traverses ~11 graph nodes; leave generous head-room.
        return self.max_agent_steps * 16 + 60

    def public_dict(self) -> dict[str, Any]:
        """Settings without secrets (safe to log or persist)."""
        data = self.model_dump(exclude={"azure_openai_api_key"})
        data["azure_api_key_set"] = bool(self.api_key)
        return data


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    settings = Settings()
    register_secret(settings.api_key)
    return settings


def reload_settings() -> Settings:
    get_settings.cache_clear()
    return get_settings()
