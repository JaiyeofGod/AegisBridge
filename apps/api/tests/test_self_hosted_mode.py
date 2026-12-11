"""Self-hosted runtime security behavior."""

from app.core.config import Settings
from app.core.production import (
    SelfHostedConfigError,
    is_production,
    is_self_hosted,
    require_self_hosted,
)
from app.security.sessions import cookie_secure


def _self_hosted(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "APP_ENV": "selfhosted",
        "SESSION_SECRET": "s" * 64,
        "SESSION_COOKIE_SECURE": False,
        "CORS_ORIGINS": "http://localhost:8080",
        "TRUSTED_HOSTS": "localhost,127.0.0.1",
        "DATABASE_URL": "postgresql+psycopg://aegis:secret@postgres:5432/aegis",
        "REDIS_URL": "redis://valkey:6379/0",
        "CELERY_BROKER_URL": "redis://valkey:6379/0",
        "OBJECT_STORAGE_PROVIDER": "seaweedfs",
        "S3_ENDPOINT_URL": "http://seaweedfs:8333",
        "AWS_ACCESS_KEY_ID": "local-access",
        "AWS_SECRET_ACCESS_KEY": "local-secret",
        "S3_BUCKET": "aegis-local-evidence",
    }
    values.update(overrides)
    return Settings.model_validate(values)


def test_self_hosted_is_distinct_from_public_production() -> None:
    settings = _self_hosted()
    assert is_self_hosted(settings) is True
    assert is_production(settings) is False


def test_self_hosted_http_cookie_is_allowed_for_loopback_install() -> None:
    settings = _self_hosted()
    assert cookie_secure(settings) is False


def test_self_hosted_keeps_login_throttling_enabled() -> None:
    settings = _self_hosted()
    assert settings.login_rate_limit_active() is True


def test_valid_self_hosted_settings_are_accepted() -> None:
    require_self_hosted(_self_hosted())


def test_self_hosted_rejects_placeholder_secrets() -> None:
    try:
        require_self_hosted(
            _self_hosted(SESSION_SECRET="CHANGE_ME_RANDOM_64_CHARACTER_SESSION_SECRET")
        )
    except SelfHostedConfigError as exc:
        assert any("SESSION_SECRET" in issue for issue in exc.issues)
    else:
        raise AssertionError("placeholder session secret was accepted")
