"""Configuration, validated at startup rather than discovered at 3am."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from shortlist.settings import Settings


def test_the_user_agent_identifies_the_system_and_carries_a_contact() -> None:
    agent = Settings(contact_email="someone@example.com").user_agent
    assert agent.startswith("shortlist/")
    assert "someone@example.com" in agent
    assert "http" in agent


def test_an_unreachable_contact_address_is_rejected() -> None:
    """It goes into the user agent on every request this system makes."""
    for bad in ("not-an-email", "missing@tld", ""):
        with pytest.raises(ValueError, match="reachable address"):
            Settings(contact_email=bad)


def test_a_half_configured_credential_is_rejected_at_startup() -> None:
    """One of two Adzuna values would fail at request time on every run forever."""
    with pytest.raises(ValueError, match="SHORTLIST_ADZUNA_APP_KEY"):
        Settings(adzuna_app_id="abc")
    with pytest.raises(ValueError, match="SHORTLIST_USAJOBS_USER_AGENT_EMAIL"):
        Settings(usajobs_api_key="abc")
    with pytest.raises(ValueError, match="SHORTLIST_GMAIL_TOKEN_FILE"):
        Settings(gmail_client_secret_file=Path("secret.json"))

    # Both, or neither, both fine.
    assert Settings(adzuna_app_id="a", adzuna_app_key="b").adzuna_app_id is not None
    assert Settings().adzuna_app_id is None


def test_the_database_url_must_use_the_async_driver() -> None:
    with pytest.raises(ValueError, match="asyncpg"):
        Settings(database_url="postgresql://user:pass@host/db")
    settings = Settings(database_url="postgresql+asyncpg://user:pass@host/db")
    assert settings.sync_database_url.startswith("postgresql+psycopg://")


def test_secrets_never_render_in_a_repr() -> None:
    settings = Settings(
        anthropic_api_key="sk-secret-value", adzuna_app_id="id", adzuna_app_key="key"
    )
    rendered = repr(settings) + str(settings.model_dump())
    assert "sk-secret-value" not in rendered
    assert settings.anthropic_api_key is not None
    assert settings.anthropic_api_key.get_secret_value() == "sk-secret-value"


def test_settings_are_frozen() -> None:
    """Nothing reconfigures the system halfway through a run."""
    settings = Settings()
    with pytest.raises(ValueError, match="frozen"):
        settings.daily_batch_cap = 5  # type: ignore[misc]


def test_extraction_backend_is_derived_from_whether_a_key_exists() -> None:
    assert Settings().extraction_is_llm_backed is False
    assert Settings(anthropic_api_key="sk-x").extraction_is_llm_backed is True


@pytest.mark.parametrize("blank", ["", "   ", "\n", "\t "], ids=["empty", "spaces", "nl", "tab"])
def test_a_blank_key_counts_as_no_key(blank: str) -> None:
    """.env.example declares the variable with an empty value, as it should.

    Copying that file to .env therefore yields SecretStr("") rather than None.
    Reading it as configured builds the Anthropic extractor, which then fails
    authentication on every posting and leaves requirements empty, so the
    tailoring engine gets no posting signal and returns the same resume for
    every job. The fallback it should have taken needs no key at all, so a
    blank value has to mean unset.
    """
    assert Settings(anthropic_api_key=blank).extraction_is_llm_backed is False


def test_the_eeo_override_path_sits_under_the_config_directory(tmp_path: Path) -> None:
    settings = Settings(config_dir=tmp_path)
    assert settings.eeo_override_path == tmp_path / "eeo_override.yaml"
    assert not settings.eeo_override_path.exists(), "absence is the safe default"


@pytest.mark.parametrize(
    "name", ["browser_profile_dir", "gmail_client_secret_file", "gmail_token_file"]
)
@pytest.mark.parametrize("blank", ["", "  ", "\t"], ids=["empty", "spaces", "tab"])
def test_a_blank_path_setting_is_none_not_the_current_directory(name: str, blank: str) -> None:
    """Pydantic turns "" into Path("."), which is truthy, and that is the trap.

    .env.example declares these empty, so a copied .env hands over "". Every
    guard on them is written as "if the setting is set", and Path(".") passes
    it. For browser_profile_dir that means the fill driver silently opens a
    persistent Chrome profile in the repository root instead of saying the
    setting is missing, which is the kind of failure nobody connects back to a
    blank line in a config file.
    """
    overrides: dict[str, Any] = {name: blank}
    assert getattr(Settings(**overrides), name) is None


def test_a_real_path_setting_still_survives(tmp_path: Path) -> None:
    """The other half. The gmail pair has to be set together or neither."""
    assert Settings(browser_profile_dir=str(tmp_path)).browser_profile_dir == tmp_path
    paired = Settings(
        gmail_client_secret_file=str(tmp_path / "client.json"),
        gmail_token_file=str(tmp_path / "token.json"),
    )
    assert paired.gmail_client_secret_file == tmp_path / "client.json"
    assert paired.gmail_token_file == tmp_path / "token.json"


def test_one_blank_gmail_path_reads_as_neither_set_rather_than_half_configured() -> None:
    """Blanking has to happen before the pairing check, or a copied .env fails.

    gmail_client_secret_file and gmail_token_file must be set together. If ""
    became Path("."), a freshly copied .env would satisfy the pairing with two
    directories that are not credential files, and the Gmail adapter would fail
    at the first API call rather than reporting itself disabled at startup.
    """
    both_blank = Settings(gmail_client_secret_file="", gmail_token_file="")
    assert both_blank.gmail_client_secret_file is None
    assert both_blank.gmail_token_file is None
