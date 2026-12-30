"""单元测试：回放参数校验（T053）。"""

from datetime import UTC, datetime, timedelta
from typing import cast
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncConnection

from finrecagent.core.errors import InvalidTimeRange, ValidationFailed
from finrecagent.core.security import Principal
from finrecagent.domain.services import replay

NOW = datetime(2026, 12, 29, 10, 0, tzinfo=UTC)


def _principal() -> Principal:
    return Principal(subject="auditor-01", roles=("auditor",))


async def test_multiple_conditions_are_rejected() -> None:
    conn = cast(AsyncConnection, None)
    with pytest.raises(ValidationFailed):
        await replay(
            conn,
            principal=_principal(),
            correlation_id=uuid4(),
            customer_id=uuid4(),
            recommendation_id="REC-1",
            time_from=None,
            time_to=None,
            page=1,
            page_size=100,
        )


async def test_no_condition_is_rejected() -> None:
    conn = cast(AsyncConnection, None)
    with pytest.raises(ValidationFailed):
        await replay(
            conn,
            principal=_principal(),
            correlation_id=uuid4(),
            customer_id=None,
            recommendation_id=None,
            time_from=None,
            time_to=None,
            page=1,
            page_size=100,
        )


async def test_half_time_range_is_rejected() -> None:
    conn = cast(AsyncConnection, None)
    with pytest.raises(InvalidTimeRange):
        await replay(
            conn,
            principal=_principal(),
            correlation_id=uuid4(),
            customer_id=None,
            recommendation_id=None,
            time_from=NOW,
            time_to=None,
            page=1,
            page_size=100,
        )


async def test_reversed_range_is_rejected() -> None:
    conn = cast(AsyncConnection, None)
    with pytest.raises(InvalidTimeRange):
        await replay(
            conn,
            principal=_principal(),
            correlation_id=uuid4(),
            customer_id=None,
            recommendation_id=None,
            time_from=NOW + timedelta(hours=1),
            time_to=NOW,
            page=1,
            page_size=100,
        )
