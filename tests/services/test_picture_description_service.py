"""Tests for PictureDescriptionService against real Docling documents."""

from __future__ import annotations

import base64
import io
from types import SimpleNamespace
from typing import Any

import pytest
from docling_core.types.doc import DoclingDocument, ImageRef, PictureItem
from docling_core.types.doc.items.picture.meta import (
    PictureClassificationMetaField,
    PictureClassificationPrediction,
    PictureMeta,
)
from PIL import Image

from nest.core.models import LLMCompletionResult
from nest.services.picture_description_service import (
    DESCRIPTION_PROMPT,
    MERMAID_PROMPT,
    PictureDescriptionService,
    requires_description,
)


class WidthKeyedVisionProvider:
    """Vision provider that identifies each picture by the width of the image it receives.

    Replies map width to a completion result or None. Requests are recorded as
    (width, prompt, mime type). Any width without a reply raises.
    """

    model_name = "test-vision-model"

    def __init__(self, replies: dict[int, LLMCompletionResult | None]) -> None:
        self._replies = replies
        self.requests: list[tuple[int, str, str]] = []

    def complete_with_image(
        self, prompt: str, image_base64: str, mime_type: str = "image/png"
    ) -> LLMCompletionResult | None:
        width = Image.open(io.BytesIO(base64.b64decode(image_base64))).width
        self.requests.append((width, prompt, mime_type))
        return self._replies[width]


def _reply(text: str, prompt: int = 10, completion: int = 5) -> LLMCompletionResult:
    return LLMCompletionResult(text=text, prompt_tokens=prompt, completion_tokens=completion)


def _picture(
    document: DoclingDocument,
    width: int,
    *predictions: tuple[str, float],
    with_image: bool = True,
) -> PictureItem:
    image = ImageRef.from_pil(Image.new("RGB", (width, 8), "white"), dpi=72) if with_image else None
    picture = document.add_picture(image=image)
    if predictions:
        picture.meta = PictureMeta(
            classification=PictureClassificationMetaField(
                predictions=[
                    PictureClassificationPrediction(class_name=name, confidence=score)
                    for name, score in predictions
                ]
            )
        )
    return picture


def _conversion(document: DoclingDocument) -> Any:
    """The slice of Docling's ConversionResult that the service reads."""
    return SimpleNamespace(document=document, input=SimpleNamespace(file="test.pdf"))


def _describe(document: DoclingDocument, provider: WidthKeyedVisionProvider):
    return PictureDescriptionService(vision_provider=provider).describe(_conversion(document))


def test_pictures_are_routed_by_top_classification_and_written_into_the_markdown() -> None:
    document = DoclingDocument(name="doc")
    _picture(document, 11, ("flow_chart", 0.8), ("natural_image", 0.1))
    _picture(document, 12, ("block_diagram", 0.5))
    _picture(document, 13, ("bar_chart", 0.9))
    _picture(document, 14, ("flow_chart", 0.3), ("natural_image", 0.2))
    _picture(document, 15, ("natural_image", 0.4), ("flow_chart", 0.45))
    _picture(document, 16)
    _picture(document, 17, ("logo", 0.9))
    _picture(document, 18, ("signature", 0.6))
    provider = WidthKeyedVisionProvider(
        {
            11: _reply("```mermaid\nflowchart LR\nA-->B\n```", 100, 20),
            12: _reply("```mermaid\ngraph TD\nC-->D\n```", 50, 10),
            13: _reply("Bar chart of revenue", 30, 6),
            14: _reply("Boxes", 1, 1),
            15: _reply("Faint diagram", 1, 1),
            16: _reply("Unclassified picture", 1, 1),
        }
    )

    result = _describe(document, provider)

    prompts = {width: prompt for width, prompt, _ in provider.requests}
    assert prompts == {
        11: MERMAID_PROMPT,
        12: MERMAID_PROMPT,
        13: DESCRIPTION_PROMPT,
        14: DESCRIPTION_PROMPT,
        15: DESCRIPTION_PROMPT,
        16: DESCRIPTION_PROMPT,
    }
    assert {mime for _, _, mime in provider.requests} == {"image/png"}
    assert (result.images_described, result.images_mermaid) == (6, 2)
    assert (result.images_skipped, result.images_failed) == (2, 0)
    assert (result.prompt_tokens, result.completion_tokens) == (183, 39)
    markdown = document.export_to_markdown()
    assert "```mermaid\nflowchart LR\nA-->B\n```" in markdown
    assert "```mermaid\ngraph TD\nC-->D\n```" in markdown
    assert "Bar chart of revenue" in markdown
    assert "Unclassified picture" in markdown
    pictures = [item for item, _ in document.iterate_items() if isinstance(item, PictureItem)]
    assert pictures[2].meta is not None
    assert pictures[2].meta.description is not None
    assert pictures[2].meta.description.created_by == "test-vision-model"
    assert pictures[6].meta is not None
    assert pictures[6].meta.description is None


def test_each_picture_fails_on_its_own_without_blocking_the_rest() -> None:
    document = DoclingDocument(name="doc")
    _picture(document, 21, ("natural_image", 0.9))
    _picture(document, 22, ("bar_chart", 0.9))
    _picture(document, 23, ("bar_chart", 0.9))
    _picture(document, 24, ("bar_chart", 0.9))
    _picture(document, 25, ("natural_image", 0.9), with_image=False)
    provider = WidthKeyedVisionProvider(
        {21: _reply("Good description"), 22: None, 23: _reply("   "), 24: _reply("")}
    )

    result = _describe(document, provider)

    assert sorted(width for width, _, _ in provider.requests) == [21, 22, 23, 24]
    assert (result.images_described, result.images_failed) == (1, 4)
    markdown = document.export_to_markdown()
    assert "Good description" in markdown


def test_a_provider_that_raises_for_one_picture_is_counted_failed() -> None:
    document = DoclingDocument(name="doc")
    _picture(document, 31, ("natural_image", 0.9))
    _picture(document, 32, ("natural_image", 0.9))

    class RaisingProvider(WidthKeyedVisionProvider):
        def complete_with_image(
            self, prompt: str, image_base64: str, mime_type: str = "image/png"
        ) -> LLMCompletionResult | None:
            width = Image.open(io.BytesIO(base64.b64decode(image_base64))).width
            if width == 31:
                raise RuntimeError("provider exploded")
            return super().complete_with_image(prompt, image_base64, mime_type)

    result = _describe(document, RaisingProvider({32: _reply("Survivor")}))

    assert (result.images_described, result.images_failed) == (1, 1)
    assert "Survivor" in document.export_to_markdown()


def test_document_without_pictures_makes_no_requests() -> None:
    provider = WidthKeyedVisionProvider({})

    result = _describe(DoclingDocument(name="empty"), provider)

    assert provider.requests == []
    assert result.images_described == result.images_failed == result.images_skipped == 0


@pytest.mark.parametrize(
    ("predictions", "expected"),
    [
        ([("bar_chart", 0.9)], True),
        ([], True),
        ([("logo", 0.9)], False),
        ([("logo", 0.2)], True),
    ],
    ids=["chart", "unclassified", "logo", "low-confidence-logo"],
)
def test_requires_description_follows_the_routing(
    predictions: list[tuple[str, float]], expected: bool
) -> None:
    document = DoclingDocument(name="doc")
    _picture(document, 41, *predictions)

    assert requires_description(_conversion(document)) is expected


def test_requires_description_is_false_without_pictures_or_with_only_skipped_ones() -> None:
    document = DoclingDocument(name="doc")
    assert requires_description(_conversion(document)) is False
    _picture(document, 42, ("logo", 0.9))
    _picture(document, 43, ("signature", 0.8))
    assert requires_description(_conversion(document)) is False
