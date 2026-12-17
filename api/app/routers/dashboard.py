"""`GET /dashboard`: progress across all conversations."""

from datetime import UTC, datetime
from typing import Annotated

import structlog
from fastapi import APIRouter, Depends

from app.dashboard import build_dashboard, window_start
from app.schemas.dashboard import DashboardOut
from app.store import Store, get_store

log = structlog.get_logger()

router = APIRouter(prefix="/dashboard", tags=["dashboard"])

StoreDep = Annotated[Store, Depends(get_store)]


@router.get("", response_model=DashboardOut)
async def get_dashboard(store: StoreDep) -> DashboardOut:
    now = datetime.now(UTC)
    since = window_start(now)
    conversations = await store.list_conversations_since(since)
    messages = await store.list_user_messages_since(since)
    learner = await store.get_settings()
    dashboard = build_dashboard(conversations, messages, now, learner.level)
    log.info(
        "dashboard_built",
        conversations=len(conversations),
        user_messages=len(messages),
        categories=len(dashboard.categories),
        pace_clips=dashboard.pace.recent_clips if dashboard.pace else 0,
    )
    return dashboard
