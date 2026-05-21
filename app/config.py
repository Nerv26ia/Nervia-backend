from pathlib import Path

from pydantic_settings import BaseSettings
from pydantic import ConfigDict, Field
from typing import Any, List

# Load backend/.env even when the process cwd is repo root or another directory
# (e.g. `PYTHONPATH=backend python -m app.modules.publishing.worker` from nervia-ai/).
BACKEND_ROOT = Path(__file__).resolve().parent.parent
_DEFAULT_ENV_FILE = BACKEND_ROOT / ".env"


class Settings(BaseSettings):
    model_config = ConfigDict(
        env_file=_DEFAULT_ENV_FILE,
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore"  # Ignore extra environment variables that aren't defined in the model
    )
    # Database
    DATABASE_URL: str
    
    # JWT
    SECRET_KEY: str
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7
    
    # CORS
    # For development: use "*" to expand to a built-in localhost + known prod list, plus CORS_ADDITIONAL_ORIGINS.
    # For production: set to exact origins, e.g. "https://app.example.com" (comma-separated).
    CORS_ORIGINS: str = "*"
    # Extra allowed origins (comma-separated), merged whenever CORS_ORIGINS is "*" or appended when explicit.
    CORS_ADDITIONAL_ORIGINS: str = ""
    
    # Stripe
    STRIPE_SECRET_KEY: str = ""
    STRIPE_WEBHOOK_SECRET: str = ""
    
    # Social Media APIs (used for future OAuth flows; publishing today uses tokens stored per account)
    LINKEDIN_CLIENT_ID: str = ""
    LINKEDIN_CLIENT_SECRET: str = ""
    LINKEDIN_OAUTH_REDIRECT_URI: str = ""
    LINKEDIN_OAUTH_SCOPES: str = ""
    # LinkedIn-Version header (YYYYMM) for v2 and /rest/* calls. Newer versions align with REST Images + Posts.
    LINKEDIN_API_VERSION: str = "202502"
    INSTAGRAM_CLIENT_ID: str = ""
    INSTAGRAM_CLIENT_SECRET: str = ""

    # Meta Webhooks (Instagram / Facebook) — same App Secret as Meta App Settings → Basic
    META_WEBHOOK_VERIFY_TOKEN: str = ""
    # Optional: if set, used for X-Hub-Signature-256 instead of INSTAGRAM_CLIENT_SECRET
    META_WEBHOOK_APP_SECRET: str = ""

    # Instagram Graph API — pin version in production (Meta deprecates old versions)
    FACEBOOK_GRAPH_API_VERSION: str = "v21.0"

    # Public HTTPS URL Instagram can fetch when a post has no image_url in extra_data.
    # Meta rejects many hosts; host a 1080×1080 (or larger) image on your CDN or static site.
    INSTAGRAM_FALLBACK_IMAGE_URL: str = ""

    # Public site origin; FastAPI is mounted under /api (e.g. https://app.nervia.io — not a separate api.* host).
    APP_PUBLIC_API_URL: str = ""

    # Instagram Business Login — must match Meta “Redirect URL” exactly (usually API host).
    INSTAGRAM_OAUTH_REDIRECT_URI: str = ""
    # Which authorize URL POST /oauth/instagram/authorization-url returns:
    #   instagram = https://www.instagram.com/oauth/authorize (same as Meta “URL de inserción”)
    #   facebook = https://www.facebook.com/.../dialog/oauth (Facebook Login)
    INSTAGRAM_OAUTH_DIALOG: str = "instagram"
    # Scopes for Facebook OAuth dialog (pages / Graph).
    INSTAGRAM_OAUTH_SCOPES: str = ""
    # Scopes for Instagram native OAuth (instagram.com/oauth/authorize).
    INSTAGRAM_NATIVE_OAUTH_SCOPES: str = ""
    INSTAGRAM_PUBLISH_TEST_MODE: bool = False

    # Where to send the browser after Instagram OAuth completes (query ?instagram_oauth=…).
    FRONTEND_PUBLIC_URL: str = ""
    
    # AI Service
    AI_PROVIDER: str = "openai"  # openai, anthropic, or empty for mock
    AI_API_KEY: str = ""
    AI_API_URL: str = "https://api.openai.com/v1"
    
    # Token encryption at rest (Fernet key, urlsafe base64). Prefer a dedicated key in production.
    TOKEN_ENCRYPTION_KEY: str = ""

    # App
    ENVIRONMENT: str = "development"
    DEBUG: bool = True

    # On-disk images for campaign posts (upload / AI). Served at /api/public/post-media/{token}.
    POST_MEDIA_STORAGE_DIR: str = ""
    POST_MEDIA_MAX_BYTES: int = Field(default=8_388_608, ge=512_000, le=20_971_520)

    # OpenAI Images API (campaign AI image mode). Uses same AI_API_KEY as text when set.
    OPENAI_IMAGE_MODEL: str = "gpt-image-1-mini"

    # Publication worker (also read from backend/.env when running `python -m app.modules.publishing.worker`)
    PUBLICATION_WORKER_POLL_INTERVAL: float = Field(default=30, ge=1)
    PUBLICATION_WORKER_BATCH_SIZE: int = Field(default=10, ge=1)
    PUBLICATION_WORKER_ID: str = ""

    # Legacy scheduled_posts worker (`python -m app.modules.scheduler.worker`)
    SCHEDULER_WORKER_POLL_INTERVAL: float = Field(default=60, ge=5)
    
    @property
    def cors_origins_list(self) -> List[str]:
        """Parse CORS origins. Returns ["*"] if CORS_ORIGINS is "*", otherwise returns list of origins."""
        if self.CORS_ORIGINS.strip() == "*":
            return ["*"]
        return [origin.strip() for origin in self.CORS_ORIGINS.split(",") if origin.strip()]


settings = Settings()


def public_api_base_origin() -> str:
    """
    APP_PUBLIC_API_URL must be the public site origin only (e.g. https://app.example.com).
    Routers mount under /api; OAuth callbacks are .../api/oauth/... — do not put /api in this env value.
    """
    return (settings.APP_PUBLIC_API_URL or "").strip().rstrip("/")


def linkedin_oauth_callback_from_app_public_only() -> str | None:
    """Callback URL implied by APP_PUBLIC_API_URL (ignores LINKEDIN_OAUTH_REDIRECT_URI)."""
    base = public_api_base_origin()
    return f"{base}/api/oauth/linkedin/callback" if base else None


def instagram_oauth_callback_from_app_public_only() -> str | None:
    base = public_api_base_origin()
    return f"{base}/api/oauth/instagram/callback" if base else None


def effective_linkedin_oauth_callback_url() -> str | None:
    explicit = (settings.LINKEDIN_OAUTH_REDIRECT_URI or "").strip().rstrip("/")
    if explicit:
        return explicit
    return linkedin_oauth_callback_from_app_public_only()


def effective_instagram_oauth_callback_url() -> str | None:
    explicit = (settings.INSTAGRAM_OAUTH_REDIRECT_URI or "").strip().rstrip("/")
    if explicit:
        return explicit
    return instagram_oauth_callback_from_app_public_only()


def meta_webhook_endpoint_url() -> str | None:
    base = public_api_base_origin()
    return f"{base}/api/meta/webhooks" if base else None


def meta_webhook_signature_secret_configured() -> bool:
    return bool((settings.META_WEBHOOK_APP_SECRET or "").strip() or (settings.INSTAGRAM_CLIENT_SECRET or "").strip())


def cors_includes_frontend_public_origin() -> bool:
    """Whether browser requests from FRONTEND_PUBLIC_URL are allowed by current CORS rules."""
    front = (settings.FRONTEND_PUBLIC_URL or "").strip().rstrip("/")
    if not front:
        return True
    if settings.CORS_ORIGINS.strip() == "*":
        return True
    allowed = [o.strip() for o in settings.CORS_ORIGINS.split(",") if o.strip()]
    return front in allowed


def production_configuration_warnings() -> list[str]:
    """Non-fatal issues for production deployments; used at API startup."""
    if (settings.ENVIRONMENT or "").lower() != "production":
        return []
    w: list[str] = []
    if not (settings.TOKEN_ENCRYPTION_KEY or "").strip():
        w.append("TOKEN_ENCRYPTION_KEY is empty; OAuth tokens fall back to SECRET_KEY-derived key.")
    if not (settings.META_WEBHOOK_VERIFY_TOKEN or "").strip():
        w.append("META_WEBHOOK_VERIFY_TOKEN is empty; Meta webhook verification will fail.")
    if settings.DEBUG:
        w.append("DEBUG=True is not recommended in production.")
    if settings.CORS_ORIGINS.strip() == "*":
        w.append("CORS_ORIGINS=* is permissive; set explicit origins in production.")
    base = public_api_base_origin()
    if base.startswith("http://") and "localhost" not in base and "127.0.0.1" not in base:
        w.append("APP_PUBLIC_API_URL uses http:// on a non-localhost host; providers require HTTPS.")
    if (settings.LINKEDIN_CLIENT_ID or "").strip() and (settings.LINKEDIN_CLIENT_SECRET or "").strip():
        if not effective_linkedin_oauth_callback_url():
            w.append("LinkedIn OAuth is partially configured but callback URL cannot be built (set APP_PUBLIC_API_URL or LINKEDIN_OAUTH_REDIRECT_URI).")
    if (settings.INSTAGRAM_CLIENT_ID or "").strip() and (settings.INSTAGRAM_CLIENT_SECRET or "").strip():
        if not effective_instagram_oauth_callback_url():
            w.append("Instagram/Meta OAuth is partially configured but callback URL cannot be built (set APP_PUBLIC_API_URL or INSTAGRAM_OAUTH_REDIRECT_URI).")
    if not (settings.FRONTEND_PUBLIC_URL or "").strip():
        w.append(
            "FRONTEND_PUBLIC_URL is empty; OAuth callbacks redirect to a localhost fallback unless set."
        )
    if (settings.FRONTEND_PUBLIC_URL or "").strip() and not cors_includes_frontend_public_origin():
        w.append("FRONTEND_PUBLIC_URL is not listed in CORS_ORIGINS; the SPA may fail API calls with credentials.")
    if (
        (settings.ENVIRONMENT or "").lower() == "production"
        and not (settings.INSTAGRAM_FALLBACK_IMAGE_URL or "").strip()
        and not settings.INSTAGRAM_PUBLISH_TEST_MODE
    ):
        w.append("INSTAGRAM_FALLBACK_IMAGE_URL is empty; Instagram publishing may fail without per-post image_url.")
    li_exp = (settings.LINKEDIN_OAUTH_REDIRECT_URI or "").strip().rstrip("/")
    li_der = linkedin_oauth_callback_from_app_public_only()
    if li_exp and li_der and li_exp != li_der:
        w.append("LINKEDIN_OAUTH_REDIRECT_URI differs from URL derived from APP_PUBLIC_API_URL; ensure LinkedIn app matches the explicit value.")
    ig_exp = (settings.INSTAGRAM_OAUTH_REDIRECT_URI or "").strip().rstrip("/")
    ig_der = instagram_oauth_callback_from_app_public_only()
    if ig_exp and ig_der and ig_exp != ig_der:
        w.append("INSTAGRAM_OAUTH_REDIRECT_URI differs from URL derived from APP_PUBLIC_API_URL; ensure Meta matches the explicit value.")
    return w


# Visible on GET /api/health → configuration.instagram_external_users_guidance when IG OAuth id+secret exist.
META_INSTAGRAM_EXTERNAL_USERS_GUIDANCE = (
    "Customers who are NOT listed under Meta Developer → App Roles (Tester/Developer/Admin) "
    "need two separate Meta dashboard steps: "
    "(1) Switch app from Development to Live once prerequisites are satisfied. "
    "(2) Obtain Advanced Access via Meta App Review for each OAuth permission your URLs request "
    "(instagram_business_* / instagram_* scopes must align with INSTAGRAM_NATIVE_OAUTH_SCOPES "
    "or INSTAGRAM_OAUTH_SCOPES — Live alone does not grant scopes until reviewed). "
    "Development mode restricts OAuth login to role holders."
)


def public_app_configuration_snapshot() -> dict[str, Any]:
    """
    Non-secret operational flags for health checks and admin UI.
    Never include credentials, tokens, or raw DATABASE_URL.
    """
    s = settings
    li_id = (s.LINKEDIN_CLIENT_ID or "").strip()
    li_secret = (s.LINKEDIN_CLIENT_SECRET or "").strip()
    ig_id = (s.INSTAGRAM_CLIENT_ID or "").strip()
    ig_secret = (s.INSTAGRAM_CLIENT_SECRET or "").strip()
    base = public_api_base_origin()
    li_cb = effective_linkedin_oauth_callback_url()
    ig_cb = effective_instagram_oauth_callback_url()
    li_derived = linkedin_oauth_callback_from_app_public_only()
    ig_derived = instagram_oauth_callback_from_app_public_only()
    li_explicit = bool((s.LINKEDIN_OAUTH_REDIRECT_URI or "").strip())
    ig_explicit = bool((s.INSTAGRAM_OAUTH_REDIRECT_URI or "").strip())
    li_mismatch = bool(
        li_explicit
        and li_derived
        and (s.LINKEDIN_OAUTH_REDIRECT_URI or "").strip().rstrip("/") != li_derived.rstrip("/")
    )
    ig_mismatch = bool(
        ig_explicit
        and ig_derived
        and (s.INSTAGRAM_OAUTH_REDIRECT_URI or "").strip().rstrip("/") != ig_derived.rstrip("/")
    )
    return {
        "environment": (s.ENVIRONMENT or "development").strip().lower(),
        "debug": bool(s.DEBUG),
        "cors_wildcard": s.CORS_ORIGINS.strip() == "*",
        "cors_includes_frontend_public_origin": cors_includes_frontend_public_origin(),
        "database_configured": bool((s.DATABASE_URL or "").strip()),
        "app_public_api_url_configured": bool((s.APP_PUBLIC_API_URL or "").strip()),
        "app_public_api_url_https": bool(base.startswith("https://")),
        "frontend_public_url_configured": bool((s.FRONTEND_PUBLIC_URL or "").strip()),
        "token_encryption_key_configured": bool((s.TOKEN_ENCRYPTION_KEY or "").strip()),
        "meta_webhook_verify_token_configured": bool((s.META_WEBHOOK_VERIFY_TOKEN or "").strip()),
        "meta_webhook_signature_secret_configured": meta_webhook_signature_secret_configured(),
        "meta_webhook_endpoint_url": meta_webhook_endpoint_url(),
        "linkedin_oauth_app_configured": bool(li_id and li_secret),
        "linkedin_oauth_redirect_uri_explicit": li_explicit,
        "linkedin_oauth_callback_url": li_cb,
        "linkedin_oauth_redirect_mismatch_with_app_public": li_mismatch,
        "linkedin_api_version": (s.LINKEDIN_API_VERSION or "202411").strip(),
        "instagram_oauth_app_configured": bool(ig_id and ig_secret),
        "instagram_oauth_redirect_uri_explicit": ig_explicit,
        "instagram_oauth_callback_url": ig_cb,
        "instagram_oauth_redirect_mismatch_with_app_public": ig_mismatch,
        "instagram_fallback_image_configured": bool((s.INSTAGRAM_FALLBACK_IMAGE_URL or "").strip()),
        "instagram_publish_test_mode": bool(s.INSTAGRAM_PUBLISH_TEST_MODE),
        # Operator checklist for releasing IG OAuth beyond internal testers / Meta Roles (see instagram_oauth docstring).
        "instagram_external_users_guidance": (
            META_INSTAGRAM_EXTERNAL_USERS_GUIDANCE if ig_id and ig_secret else ""
        ),
        "ai_configured": bool((s.AI_PROVIDER or "").strip() and (s.AI_API_KEY or "").strip()),
        "publication_worker_poll_interval_seconds": s.PUBLICATION_WORKER_POLL_INTERVAL,
        "publication_worker_batch_size": s.PUBLICATION_WORKER_BATCH_SIZE,
        "publication_worker_id_set": bool((s.PUBLICATION_WORKER_ID or "").strip()),
        "scheduler_worker_poll_interval_seconds": s.SCHEDULER_WORKER_POLL_INTERVAL,
    }
