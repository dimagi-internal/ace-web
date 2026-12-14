"""Offset/limit pagination shared across v2 list endpoints.

Pydantic generic — every list endpoint declares its response as
`Page[ItemSchema]` so the OpenAPI schema knows the item type.
"""

from __future__ import annotations

from collections.abc import Sequence

from pydantic import BaseModel, Field


class Page[T](BaseModel):
    items: list[T]
    total: int = Field(ge=0)
    offset: int = Field(ge=0)
    limit: int = Field(ge=1, le=500)


def paginate[T](items: Sequence[T], *, offset: int, limit: int) -> Page[T]:
    total = len(items)
    sliced = list(items[offset : offset + limit])
    return Page(items=sliced, total=total, offset=offset, limit=limit)
