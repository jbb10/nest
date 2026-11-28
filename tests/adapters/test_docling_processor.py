"""Tests for the DoclingProcessor adapter on real documents."""

from __future__ import annotations

import base64
import io
import re
from pathlib import Path

import pytest
from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import PdfPipelineOptions
from PIL import Image

from nest.adapters.docling_processor import DoclingProcessor


def _pipeline_options(processor: DoclingProcessor, input_format: InputFormat) -> PdfPipelineOptions:
    """Return the effective Docling pipeline options for an input format."""
    options = processor._converter.format_to_options[input_format].pipeline_options  # pyright: ignore[reportPrivateUsage]
    assert isinstance(options, PdfPipelineOptions)
    return options


@pytest.fixture(scope="module")
def processor() -> DoclingProcessor:
    return DoclingProcessor()


def _png_data_uri() -> str:
    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), "red").save(buffer, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()


class TestDoclingProcessorHtml:
    def test_html_is_converted_without_embedded_image_bytes(
        self, processor: DoclingProcessor, tmp_path: Path
    ) -> None:
        source = tmp_path / "report.html"
        data_uri = _png_data_uri()
        source.write_text(
            "<html><body><h1>Quarterly Zebrafish Report</h1>"
            "<p>Tapioca findings before.</p>"
            f'<img src="{data_uri}" alt="chart">'
            "<ul><li>Marmalade item</li></ul></body></html>",
            encoding="utf-8",
        )
        output = tmp_path / "nested" / "deep" / "report.md"

        result = processor.process(source, output)

        assert result.status == "success", result.error
        assert result.output_path == output
        markdown = output.read_text(encoding="utf-8")
        assert "Quarterly Zebrafish Report" in markdown
        assert "Tapioca findings before." in markdown
        assert "Marmalade item" in markdown
        assert "<!-- image -->" in markdown
        assert "data:image/" not in markdown
        assert data_uri.split(",", 1)[1] not in markdown

    @pytest.mark.parametrize("name", ["missing.pdf", "unsupported.xyz"])
    def test_missing_or_unsupported_source_fails_without_output(
        self, processor: DoclingProcessor, tmp_path: Path, name: str
    ) -> None:
        source = tmp_path / name
        if name.endswith(".xyz"):
            source.write_text("Some random content")
        output = tmp_path / "out" / "result.md"

        result = processor.process(source, output)

        assert result.status == "failed"
        assert result.source_path == source
        assert result.output_path is None
        assert result.error
        if name.startswith("missing"):
            assert "missing" in result.error
        assert not output.exists()


class TestDoclingProcessorPipelinePolicy:
    @pytest.mark.parametrize("input_format", [InputFormat.PDF, InputFormat.IMAGE])
    def test_default_pipeline_extracts_tables_without_picture_processing(
        self, processor: DoclingProcessor, input_format: InputFormat
    ) -> None:
        options = _pipeline_options(processor, input_format)

        assert options.do_table_structure is True
        assert options.table_structure_options.do_cell_matching is True
        assert options.do_picture_classification is False
        assert options.do_picture_description is False
        assert options.generate_picture_images is False
        assert options.ocr_options.use_cls is False
        # RapidOCR INFO records must reach ConsoleDiagnostics (download status).
        assert options.ocr_options.print_verbose is True

    @pytest.mark.parametrize("input_format", [InputFormat.PDF, InputFormat.IMAGE])
    def test_classification_pipeline_extracts_pictures_without_docling_descriptions(
        self, input_format: InputFormat
    ) -> None:
        options = _pipeline_options(DoclingProcessor(enable_classification=True), input_format)

        assert options.do_table_structure is True
        assert options.do_picture_classification is True
        assert options.generate_picture_images is True
        assert options.images_scale == 2.0
        # Descriptions come from the Nest-controlled LLM pass, never from Docling.
        assert options.do_picture_description is False
        assert options.ocr_options.use_cls is False

    def test_image_files_are_a_supported_format(self, processor: DoclingProcessor) -> None:
        assert InputFormat.IMAGE in processor.SUPPORTED_FORMATS


class TestDoclingProcessorImageFiles:
    def test_short_numeric_cells_are_not_read_upside_down(self, tmp_path: Path) -> None:
        """Short cells like ``69%`` must not come back rotated as ``%69``."""
        from PIL import ImageDraw, ImageFont

        values = ["69%", "65%", "67%", "61%", "81%", "68%", "66%", "89%", "19%", "86%"]
        font = ImageFont.load_default(size=11)
        image = Image.new("RGB", (720, 200), "white")
        draw = ImageDraw.Draw(image)
        for row in range(10):
            for col in range(12):
                text = values[(row + col) % len(values)]
                draw.text((10 + col * 58, 10 + row * 18), text, fill="black", font=font)
        source = tmp_path / "percentages.png"
        image.save(source)
        output = tmp_path / "percentages.md"

        result = DoclingProcessor().process(source, output)

        assert result.status == "success", result.error
        markdown = output.read_text()
        assert re.findall(r"%\d+", markdown) == []
        assert len(re.findall(r"\d+%", markdown)) >= 100


class TestDoclingProcessorConvert:
    def test_convert_returns_the_docling_conversion_result(self, tmp_path: Path) -> None:
        source = tmp_path / "doc.html"
        source.write_text("<html><body><p>Hello convert</p></body></html>", encoding="utf-8")

        converted = DoclingProcessor(enable_classification=True).convert(source)

        assert "Hello convert" in converted.document.export_to_markdown()

    def test_process_with_classification_writes_markdown(self, tmp_path: Path) -> None:
        source = tmp_path / "doc.html"
        source.write_text("<html><body><p>Hello classified</p></body></html>", encoding="utf-8")
        output = tmp_path / "doc.md"

        result = DoclingProcessor(enable_classification=True).process(source, output)

        assert result.status == "success", result.error
        assert "Hello classified" in output.read_text(encoding="utf-8")
