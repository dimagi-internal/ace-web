"""JSON renderer (pydantic-core's writer) + problem+json content-type override."""
from __future__ import annotations

from ninja.renderers import BaseRenderer
from pydantic_core import to_json


class JsonRenderer(BaseRenderer):
    media_type = "application/json"

    def render(self, request, data, *, response_status):
        return to_json(data, inf_nan_mode="null")

