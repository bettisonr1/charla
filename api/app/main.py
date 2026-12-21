import structlog
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.logging import configure_logging
from app.routers import conversations, dashboard, health, memory, voice
from app.routers import settings as settings_router


def create_app() -> FastAPI:
    configure_logging()
    app = FastAPI(title="Charla API")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(health.router)
    app.include_router(conversations.router)
    app.include_router(dashboard.router)
    app.include_router(memory.router)
    app.include_router(settings_router.router)
    app.include_router(voice.router)
    structlog.get_logger().info("app_created", env=settings.env)
    return app


app = create_app()
