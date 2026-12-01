"""Authenticated references to the examples installed with a local teaching archive."""

from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from django.conf import settings
from django.views.decorators.cache import never_cache
from pydantic import BaseModel, Field, ValidationError
from rest_framework.decorators import api_view
from rest_framework.response import Response

from bank.analyst import analyst_required

Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class Example(BaseModel):
    name: str
    id: UUID
    score: Annotated[float, Field(ge=0, le=1)]
    action: Literal["allow", "confirm"]
    snapshot: Sha256


class Comparison(BaseModel):
    title: str
    outcome: str
    comparison: str
    rows: tuple[Example, Example]


class TeachingManifest(BaseModel):
    deployment: Sha256
    pairs: Annotated[list[Comparison], Field(min_length=1)]


@never_cache
@api_view(["GET"])
def teaching_examples(request):
    analyst_required(request.user)
    path = Path(settings.BASE_DIR) / ".local/issue29-teaching-examples.json"
    try:
        manifest = TeachingManifest.model_validate_json(path.read_bytes())
    except FileNotFoundError:
        return Response({"status": "unavailable", "message": "Учебные примеры не установлены на этом стенде."})
    except OSError, ValidationError:
        return Response({"status": "unavailable", "message": "Не удалось прочитать список учебных примеров."})
    return Response({"status": "available", **manifest.model_dump(mode="json")})
