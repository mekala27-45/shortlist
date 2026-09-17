"""Runtime configuration.

Every secret this system touches arrives through the environment and is
validated here at import time of the application, not at the point of use. A
missing Gmail token surfaces as a startup error naming the variable, not as an
AttributeError four layers into an adapter at 3am on a cron run.

Nothing in this module reads a file inside the repository. The one file it does
read, the EEO override, is gitignored and its absence is the safe default.
"""

from __future__ import annotations

import os
from functools import lru_cache
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# The daily prepared batch ceiling. Configurable down, never up. Volume past
# this point makes applications worse and gets accounts flagged.
BATCH_CAP_CEILING = 25

# One request per domain per two seconds on the generic career page adapter.
GENERIC_CRAWL_MIN_INTERVAL_SECONDS = 2.0


class Settings(BaseSettings):
    """Validated process configuration.

    Field names map to environment variables with the ``SHORTLIST_`` prefix,
    so ``database_url`` reads ``SHORTLIST_DATABASE_URL``.
    """

    model_config = SettingsConfigDict(
        env_prefix="SHORTLIST_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
    )

    env: Literal["local", "ci", "production"] = "local"

    # --- Database ---------------------------------------------------------
    database_url: str = "postgresql+asyncpg://shortlist:shortlist@localhost:5432/shortlist"

    # --- Outbound identity ------------------------------------------------
    # Sent to job APIs in the User-Agent, which is the polite thing to do and
    # the reason it must not have a real default: a default address means every
    # person who clones this repository introduces themselves to every job board
    # as whoever wrote it. Set SHORTLIST_CONTACT_EMAIL in .env.
    contact_email: str = "you@example.com"
    user_agent_product: str = "shortlist"
    user_agent_url: str = "https://github.com/mekala27-45/shortlist"

    # --- Requirement extraction ------------------------------------------
    anthropic_api_key: SecretStr | None = None
    anthropic_base_url: str | None = None
    extraction_model: str = "claude-sonnet-4-5-20250929"
    extraction_max_concurrency: Annotated[int, Field(ge=1, le=32)] = 4
    extraction_timeout_seconds: Annotated[float, Field(gt=0)] = 90.0

    # --- Embeddings -------------------------------------------------------
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    embedding_cache_dir: Path = Path(".shortlist_cache/embeddings")
    embedding_dimensions: Annotated[int, Field(ge=64, le=4096)] = 384

    # --- Gmail. Read-only scope, permanently. -----------------------------
    gmail_client_secret_file: Path | None = None
    gmail_token_file: Path | None = None
    gmail_alert_label: str = "job-alerts"
    gmail_lookback_days: Annotated[int, Field(ge=1, le=90)] = 3

    # --- Aggregator credentials. All optional. ----------------------------
    adzuna_app_id: SecretStr | None = None
    adzuna_app_key: SecretStr | None = None
    jsearch_rapidapi_key: SecretStr | None = None
    usajobs_api_key: SecretStr | None = None
    usajobs_user_agent_email: str | None = None

    # --- Phase 3 browser driver. Declared here so the profile path is never
    # hardcoded and never committed. ---------------------------------------
    browser_profile_dir: Path | None = None
    artifact_dir: Path = Path("var/artifacts")

    # --- Behaviour --------------------------------------------------------
    daily_batch_cap: Annotated[int, Field(ge=1)] = BATCH_CAP_CEILING
    http_timeout_seconds: Annotated[float, Field(gt=0)] = 30.0
    http_max_retries: Annotated[int, Field(ge=0, le=10)] = 3
    generic_crawl_interval_seconds: Annotated[float, Field(ge=0.0)] = (
        GENERIC_CRAWL_MIN_INTERVAL_SECONDS
    )
    ats_resolver_negative_ttl_days: Annotated[int, Field(ge=1)] = 30
    ats_resolver_positive_ttl_days: Annotated[int, Field(ge=1)] = 180
    closed_after_missed_runs: Annotated[int, Field(ge=1)] = 2
    repost_gap_days: Annotated[int, Field(ge=1)] = 21

    config_dir: Path = Path("config")

    # --- Logging ----------------------------------------------------------
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_json: bool = False

    @field_validator(
        "browser_profile_dir",
        "gmail_client_secret_file",
        "gmail_token_file",
        mode="before",
    )
    @classmethod
    def _a_blank_path_is_no_path(cls, value: object) -> object:
        """An empty .env line means unset, not the current directory.

        .env.example declares these variables with empty values, which is the
        right way to document them, and a copied .env therefore hands over "".
        Pydantic coerces that to Path("."), which is truthy, so every guard
        written as ``if settings.browser_profile_dir`` passes and the fill
        driver launches a persistent Chrome profile into the repository root
        instead of telling the user the setting is missing. Blank means None.
        """
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("daily_batch_cap")
    @classmethod
    def _cap_is_configurable_down_only(cls, value: int) -> int:
        if value > BATCH_CAP_CEILING:
            msg = (
                f"SHORTLIST_DAILY_BATCH_CAP is {value}. The ceiling is "
                f"{BATCH_CAP_CEILING} and it is not configurable upward. "
                "Preparing more than that in a day makes every application "
                "worse and gets accounts flagged."
            )
            raise ValueError(msg)
        return value

    @field_validator("generic_crawl_interval_seconds")
    @classmethod
    def _crawl_interval_floor(cls, value: float) -> float:
        if value < GENERIC_CRAWL_MIN_INTERVAL_SECONDS:
            msg = (
                f"SHORTLIST_GENERIC_CRAWL_INTERVAL_SECONDS is {value}. The "
                f"floor is {GENERIC_CRAWL_MIN_INTERVAL_SECONDS} seconds per "
                "domain and it is not configurable downward."
            )
            raise ValueError(msg)
        return value

    @field_validator("contact_email")
    @classmethod
    def _contact_email_is_real(cls, value: str) -> str:
        if "@" not in value or "." not in value.rsplit("@", maxsplit=1)[-1]:
            msg = (
                "SHORTLIST_CONTACT_EMAIL must be a reachable address. It goes "
                "into the user agent on every request this system makes, and a "
                "site operator who wants it blocked needs somewhere to write."
            )
            raise ValueError(msg)
        return value

    @field_validator("database_url")
    @classmethod
    def _async_driver(cls, value: str) -> str:
        if not value.startswith("postgresql+asyncpg://"):
            msg = (
                "SHORTLIST_DATABASE_URL must use the postgresql+asyncpg driver, "
                f"got {value.split('://', maxsplit=1)[0]!r}. Alembic rewrites it to psycopg "
                "for migrations on its own."
            )
            raise ValueError(msg)
        return value

    @model_validator(mode="after")
    def _credential_pairs_are_complete(self) -> Settings:
        """A half-configured credential is worse than none.

        An adapter with one of two Adzuna values would fail at request time on
        every run forever. Catch it here where the message can name the
        variable.
        """
        if bool(self.adzuna_app_id) != bool(self.adzuna_app_key):
            msg = (
                "Adzuna needs both SHORTLIST_ADZUNA_APP_ID and "
                "SHORTLIST_ADZUNA_APP_KEY, or neither. Set both to enable the "
                "adapter, leave both blank to skip it."
            )
            raise ValueError(msg)
        if bool(self.usajobs_api_key) != bool(self.usajobs_user_agent_email):
            msg = (
                "USAJOBS needs both SHORTLIST_USAJOBS_API_KEY and "
                "SHORTLIST_USAJOBS_USER_AGENT_EMAIL, or neither. The API "
                "requires the registered email in the User-Agent header."
            )
            raise ValueError(msg)
        if bool(self.gmail_client_secret_file) != bool(self.gmail_token_file):
            msg = (
                "Gmail needs both SHORTLIST_GMAIL_CLIENT_SECRET_FILE and "
                "SHORTLIST_GMAIL_TOKEN_FILE, or neither. Run "
                "'shortlist gmail-auth' once to produce the token file."
            )
            raise ValueError(msg)
        return self

    # --- Derived values ---------------------------------------------------

    @property
    def user_agent(self) -> str:
        """The single user agent string every outbound request carries.

        Descriptive, versioned, and carrying a contact address. There is no
        code path in this repository that sets a different one, and none that
        spoofs a browser.
        """
        return (
            f"{self.user_agent_product}/{_package_version()} "
            f"(+{self.user_agent_url}; {self.contact_email})"
        )

    @property
    def sync_database_url(self) -> str:
        """The same database, through psycopg, for Alembic."""
        return self.database_url.replace("postgresql+asyncpg://", "postgresql+psycopg://")

    @property
    def extraction_is_llm_backed(self) -> bool:
        """An empty key is no key.

        .env.example ships the variable declared with an empty value, which is
        the right way to document it, so copying the file to .env yields
        SecretStr("") rather than None. Reading that as configured builds the
        Anthropic extractor, which then fails authentication on every posting
        and leaves requirements empty, instead of falling back to the
        vocabulary extractor that needs no key and no money.
        """
        key = self.anthropic_api_key
        return key is not None and bool(key.get_secret_value().strip())

    @property
    def eeo_override_path(self) -> Path:
        """Location of the gitignored per-field EEO override file.

        Absent by default. Its absence means every demographic question is
        answered 'I do not wish to answer'.
        """
        return self.config_dir / "eeo_override.yaml"


def _package_version() -> str:
    """The installed version, for the user agent.

    Read from package metadata rather than by importing the package, so that
    settings has no import edge back into the package root.
    """
    try:
        return version("shortlist-core")
    except PackageNotFoundError:  # pragma: no cover - only when running from a source tree
        return "0.0.0+local"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Process-wide settings, validated once.

    Call this at startup so a configuration error surfaces before any work
    begins rather than partway through an ingestion run.
    """
    return Settings()


def reset_settings_cache() -> None:
    """Drop the cached Settings. Tests use this after patching the environment."""
    get_settings.cache_clear()


def env_flag(name: str, *, default: bool = False) -> bool:
    """Read a boolean from the raw environment.

    Used only for test and CI switches that must be readable before Settings
    can be constructed.
    """
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}
