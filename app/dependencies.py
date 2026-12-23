from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import Header

from app.errors import ApiError


def get_participant_id(
    x_participant_id: Annotated[
        str | None,
        Header(alias="X-Participant-Id"),
    ] = None,
) -> UUID:
    """Parse the participant bearer identifier from the request header."""
    if not x_participant_id:
        raise ApiError(
            401,
            "participant_id_required",
            "Требуется заголовок X-Participant-Id.",
        )
    try:
        return UUID(x_participant_id.strip())
    except (ValueError, AttributeError) as exc:
        raise ApiError(
            401,
            "participant_id_invalid",
            "Некорректный X-Participant-Id.",
        ) from exc
