"""Learner memory endpoints: the mistake patterns behind the profile screen (phase 7)."""

from typing import Annotated
from uuid import UUID

import structlog
from fastapi import APIRouter, Depends, HTTPException

from app.memory import pattern_views
from app.schemas.memory import PatternOut, PatternStatusUpdate, StatusSource
from app.store import Store, get_store

log = structlog.get_logger()

router = APIRouter(prefix="/memory", tags=["memory"])

StoreDep = Annotated[Store, Depends(get_store)]


async def _views(store: Store) -> list[PatternOut]:
    patterns = await store.list_patterns()
    hits = await store.list_pattern_hits()
    practice = await store.list_practice()
    messages = await store.get_messages(sorted({h.message_id for h in hits}))
    return pattern_views(patterns, hits, practice, {m.id: m for m in messages})


@router.get("/patterns", response_model=list[PatternOut])
async def list_patterns(store: StoreDep) -> list[PatternOut]:
    return await _views(store)


@router.patch("/patterns/{pattern_id}", response_model=PatternOut)
async def update_pattern(
    pattern_id: UUID, body: PatternStatusUpdate, store: StoreDep
) -> PatternOut:
    """The learner overrides a pattern's status. The rule never overrides this (decision 7)."""
    pattern = await store.set_pattern_status(pattern_id, body.status, StatusSource.LEARNER)
    if pattern is None:
        raise HTTPException(status_code=404, detail="Pattern not found")
    log.info("pattern_status_set", pattern_id=str(pattern_id), status=body.status.value)
    return next(v for v in await _views(store) if v.id == pattern_id)
