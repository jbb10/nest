"""Tests for core path computation and supported-format policy."""

from __future__ import annotations

from pathlib import Path

import pytest

from nest.core.paths import (
    ALL_SOURCE_EXTENSIONS,
    CONTEXT_TEXT_EXTENSIONS,
    IMAGE_EXTENSIONS,
    SUPPORTED_EXTENSIONS,
    is_image_extension,
    is_passthrough_extension,
    mirror_path,
    passthrough_mirror_path,
    relative_to_project,
    source_path_to_manifest_key,
)

_DOCUMENT_EXTENSIONS = {".pdf", ".docx", ".pptx", ".xlsx", ".html"}
_TEXT_EXTENSIONS = {
    ".md",
    ".txt",
    ".text",
    ".rst",
    ".csv",
    ".json",
    ".yaml",
    ".yml",
    ".toml",
    ".xml",
}
_RASTER_EXTENSIONS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp", ".gif"}


class TestSupportedFormats:
    def test_each_family_has_the_independently_expected_extensions(self) -> None:
        assert set(SUPPORTED_EXTENSIONS) == _DOCUMENT_EXTENSIONS
        assert set(CONTEXT_TEXT_EXTENSIONS) == _TEXT_EXTENSIONS
        assert set(IMAGE_EXTENSIONS) == _RASTER_EXTENSIONS

    def test_all_source_extensions_is_the_sorted_union_without_svg_or_zip(self) -> None:
        union = _DOCUMENT_EXTENSIONS | _TEXT_EXTENSIONS | _RASTER_EXTENSIONS

        assert ALL_SOURCE_EXTENSIONS == sorted(union)
        assert ".svg" not in ALL_SOURCE_EXTENSIONS
        assert ".zip" not in ALL_SOURCE_EXTENSIONS

    @pytest.mark.parametrize("suffix", [".PNG", ".Jpeg", ".png"])
    def test_image_extensions_match_case_insensitively(self, suffix: str) -> None:
        assert is_image_extension(suffix)

    @pytest.mark.parametrize("suffix", [".svg", ".pdf", ".md", ".zip"])
    def test_non_raster_extensions_are_not_images(self, suffix: str) -> None:
        assert not is_image_extension(suffix)

    @pytest.mark.parametrize("suffix", sorted(_TEXT_EXTENSIONS) + [".TXT", ".Yaml"])
    def test_text_extensions_are_passthrough(self, suffix: str) -> None:
        assert is_passthrough_extension(suffix) is True

    @pytest.mark.parametrize(
        "suffix", sorted(_DOCUMENT_EXTENSIONS | _RASTER_EXTENSIONS) + [".PDF", ".zip", ".svg"]
    )
    def test_documents_images_and_unknown_files_are_not_passthrough(self, suffix: str) -> None:
        assert is_passthrough_extension(suffix) is False


class TestMirroredPaths:
    @pytest.mark.parametrize(
        ("relative_source", "converted", "preserved"),
        [
            ("report.xlsx", "report.md", "report.xlsx"),
            (
                "contracts/2024/q1/alpha.pdf",
                "contracts/2024/q1/alpha.md",
                "contracts/2024/q1/alpha.pdf",
            ),
            ("My Important Document.pdf", "My Important Document.md", "My Important Document.pdf"),
            ("notes.v2.final.docx", "notes.v2.final.md", "notes.v2.final.docx"),
        ],
    )
    def test_converted_and_preserved_suffix_mirror_the_source_tree(
        self, tmp_path: Path, relative_source: str, converted: str, preserved: str
    ) -> None:
        source_root = tmp_path / "_nest_sources"
        target_root = tmp_path / "_nest_context"
        source = source_root / relative_source

        assert mirror_path(source, source_root, target_root) == target_root / converted
        assert passthrough_mirror_path(source, source_root, target_root) == target_root / preserved

    def test_custom_suffix_is_applied(self, tmp_path: Path) -> None:
        source_root = tmp_path / "in"

        result = mirror_path(
            source_root / "doc.pdf", source_root, tmp_path / "out", new_suffix=".txt"
        )

        assert result == tmp_path / "out" / "doc.txt"

    def test_sources_outside_the_root_are_rejected(self, tmp_path: Path) -> None:
        outside = tmp_path / "elsewhere" / "doc.pdf"
        root = tmp_path / "in"

        for function in (mirror_path, passthrough_mirror_path):
            with pytest.raises(ValueError, match="not in the subpath"):
                function(outside, root, tmp_path / "out")


class TestPortableKeys:
    @pytest.mark.parametrize(
        ("relative", "expected"),
        [
            ("manifest.json", "manifest.json"),
            ("legal/2024/q1/My Report.pdf", "legal/2024/q1/My Report.pdf"),
        ],
    )
    def test_keys_use_forward_slashes_and_keep_the_original_name(
        self, tmp_path: Path, relative: str, expected: str
    ) -> None:
        path = tmp_path / relative

        assert source_path_to_manifest_key(path, tmp_path) == expected
        assert relative_to_project(path, tmp_path) == expected

    def test_paths_outside_the_root_are_rejected(self, tmp_path: Path) -> None:
        outside = tmp_path / "elsewhere" / "doc.pdf"

        with pytest.raises(ValueError, match="not in the subpath"):
            source_path_to_manifest_key(outside, tmp_path / "in")
        with pytest.raises(ValueError, match="not in the subpath"):
            relative_to_project(outside, tmp_path / "in")
