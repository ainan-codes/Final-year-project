"""Concurrent extraction saves must not insert duplicate visit detail rows."""

import asyncio
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError

from app.schemas.extraction import ConfidenceScores, ExtractionResponse
from app.services.extraction import ExtractionService


@pytest.mark.asyncio
async def test_two_services_serialize_saves_for_one_visit():
    visit_id = uuid4()
    extraction = ExtractionResponse(confidence_scores=ConfidenceScores())
    active = 0
    peak = 0

    async def save(*args, **kwargs):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.02)
        active -= 1
        return True

    first = ExtractionService(AsyncMock())
    second = ExtractionService(AsyncMock())
    first._save_extraction_to_visit_unlocked = save
    second._save_extraction_to_visit_unlocked = save

    assert await asyncio.gather(
        first.save_extraction_to_visit(visit_id, extraction),
        second.save_extraction_to_visit(visit_id, extraction),
    ) == [True, True]
    assert peak == 1


@pytest.mark.asyncio
async def test_unique_insert_conflict_rolls_back_and_retries_once():
    db = AsyncMock()
    service = ExtractionService(db)
    extraction = ExtractionResponse(confidence_scores=ConfidenceScores())
    conflict = IntegrityError("insert", {}, Exception("duplicate"))
    service._save_extraction_to_visit_unlocked = AsyncMock(side_effect=[conflict, True])

    assert await service.save_extraction_to_visit(uuid4(), extraction)
    assert service._save_extraction_to_visit_unlocked.await_count == 2
    db.rollback.assert_awaited()
