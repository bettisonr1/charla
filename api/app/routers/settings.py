"""Learner settings: one row, read and written whole."""

from typing import Annotated

import structlog
from fastapi import APIRouter, Depends

from app.schemas.settings import LearnerSettings
from app.store import Store, get_store

log = structlog.get_logger()

router = APIRouter(prefix="/settings", tags=["settings"])

StoreDep = Annotated[Store, Depends(get_store)]


@router.get("", response_model=LearnerSettings)
async def get_settings(store: StoreDep) -> LearnerSettings:
    return await store.get_settings()


@router.put("", response_model=LearnerSettings)
async def put_settings(body: LearnerSettings, store: StoreDep) -> LearnerSettings:
    saved = await store.save_settings(body)
    log.info("settings_saved", level=saved.level.value, dialect=saved.dialect.value)
    return saved
