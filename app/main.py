import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import production_configuration_warnings, public_app_configuration_snapshot, settings

logger = logging.getLogger(__name__)
from app.modules.auth.router import router as auth_router
from app.modules.tenants.router import router as tenants_router
from app.modules.agencies.router import router as agencies_router
from app.modules.clients.router import router as clients_router
from app.modules.campaigns.router import router as campaigns_router
from app.modules.posts.router import router as posts_router
from app.modules.social.router import router as social_router
from app.modules.stripe.router import router as stripe_router
from app.modules.scheduler.router import router as scheduler_router
from app.modules.publishing.router import router as publication_tasks_router
from app.modules.meta.router import router as meta_router
from app.modules.oauth.router import router as oauth_router
from app.modules.posts.public_router import router as public_post_media_router


def _merge_cors_origins() -> tuple[list[str], bool]:
    """Build allow_origins list and whether credentials are allowed."""
    additional = [
        o.strip()
        for o in (settings.CORS_ADDITIONAL_ORIGINS or "").split(",")
        if o.strip()
    ]
    credentials = True

    if settings.CORS_ORIGINS.strip() == "*":
        cors_origins = [
            "http://localhost:5173",
            "http://localhost:3000",
            "http://localhost:8080",
            "http://127.0.0.1:5173",
            "http://127.0.0.1:3000",
            "http://localhost:5174",
            "http://127.0.0.1:5174",
            "https://app.nervia.io",
            "https://www.app.nervia.io",
        ]
        cors_origins.extend(additional)
        cors_origins = list(dict.fromkeys(cors_origins))
    else:
        cors_origins = list(dict.fromkeys([*settings.cors_origins_list, *additional]))

    return cors_origins, credentials


@asynccontextmanager
async def lifespan(app: FastAPI):
    env = (settings.ENVIRONMENT or "").lower()
    if env == "production":
        for msg in production_configuration_warnings():
            logger.warning("[production config] %s", msg)
    yield


app = FastAPI(
    title="Nervia AI API",
    description="SaaS platform for AI-powered social media campaign management",
    version="1.0.0",
    docs_url="/api/docs",
    redoc_url="/api/redoc",
    openapi_url="/api/openapi.json",
    lifespan=lifespan,
)

cors_origins, cors_credentials = _merge_cors_origins()

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=cors_credentials,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(Exception)
def log_unhandled_exception(request, exc: Exception):
    """Log every unhandled exception with full traceback so 500s are visible in backend logs."""
    if isinstance(exc, HTTPException):
        raise exc
    logger.exception(
        "Unhandled exception: %s",
        exc,
        exc_info=True,
        extra={"path": getattr(request, "url", None) and str(request.url.path)},
    )
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error"},
    )


# Include routers
app.include_router(auth_router, prefix="/api")
app.include_router(tenants_router, prefix="/api")
app.include_router(agencies_router, prefix="/api")
app.include_router(clients_router, prefix="/api")
app.include_router(campaigns_router, prefix="/api")
app.include_router(posts_router, prefix="/api")
app.include_router(social_router, prefix="/api")
app.include_router(stripe_router, prefix="/api")
app.include_router(scheduler_router, prefix="/api")
app.include_router(publication_tasks_router, prefix="/api")
app.include_router(meta_router, prefix="/api")
app.include_router(oauth_router, prefix="/api")
app.include_router(public_post_media_router, prefix="/api/public")


@app.get("/")
def root():
    return {"message": "Nervia AI API", "version": "1.0.0"}


@app.get("/health")
def health_check():
    return {"status": "healthy"}


@app.get("/api/health")
def health_check_api():
    """Same as /health but under /api for reverse proxies that only forward /api."""
    meta_token_ok = bool((settings.META_WEBHOOK_VERIFY_TOKEN or "").strip())
    return {
        "status": "healthy",
        "service": "nervia-api",
        # Helps verify production env without pasting secrets; Meta webhook verify needs this true.
        "meta_webhook_verify_token_configured": meta_token_ok,
        "configuration": public_app_configuration_snapshot(),
    }
