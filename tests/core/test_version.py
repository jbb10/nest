"""Tests for core/version.py - semver parsing, sorting and comparison."""

import pytest

from nest.core.version import Version, compare_versions, is_newer, parse_version, sort_versions


class TestParseVersion:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("v1.2.3", Version(1, 2, 3)),
            ("1.2.3", Version(1, 2, 3)),
            ("v0.0.0", Version(0, 0, 0)),
            ("v10.20.300", Version(10, 20, 300)),
            ("  v1.0.0  ", Version(1, 0, 0)),
        ],
    )
    def test_valid_versions(self, text: str, expected: Version) -> None:
        assert parse_version(text) == expected

    @pytest.mark.parametrize(
        "text", ["latest", "beta", "docs-update", "v1.2", "v1.2.3.4", "v1.2.3-beta", ""]
    )
    def test_invalid_grammar_returns_none(self, text: str) -> None:
        assert parse_version(text) is None


class TestSortVersions:
    def test_sorts_numerically_newest_first_normalizing_filtering_and_deduplicating(self) -> None:
        tags = ["v1.9.0", "latest", "1.10.0", "v1.10.0", "v2.0.0", "beta", "v1.0.2", "v1.0.10"]

        assert sort_versions(tags) == ["2.0.0", "1.10.0", "1.9.0", "1.0.10", "1.0.2"]

    def test_nothing_sortable_returns_empty(self) -> None:
        assert sort_versions([]) == []
        assert sort_versions(["latest", "nightly"]) == []


class TestCompareVersions:
    def test_annotates_latest_and_installed(self) -> None:
        assert compare_versions("0.1.2", ["0.1.3", "0.1.2", "0.1.1"]) == [
            ("0.1.3", "(latest)"),
            ("0.1.2", "(installed)"),
            ("0.1.1", ""),
        ]

    def test_installed_latest_version_gets_both_annotations_and_v_prefix_is_ignored(self) -> None:
        assert compare_versions("v0.1.3", ["0.1.3", "0.1.2"]) == [
            ("0.1.3", "(installed) (latest)"),
            ("0.1.2", ""),
        ]

    def test_installed_version_missing_from_the_list_is_not_annotated(self) -> None:
        assert compare_versions("0.0.9", ["0.1.3", "0.1.2"]) == [
            ("0.1.3", "(latest)"),
            ("0.1.2", ""),
        ]

    def test_empty_available_list(self) -> None:
        assert compare_versions("1.0.0", []) == []


class TestIsNewer:
    @pytest.mark.parametrize(
        ("a", "b", "expected"),
        [
            ("1.0.1", "1.0.0", True),
            ("1.10.0", "1.9.0", True),
            ("2.0.0", "1.9.9", True),
            ("v2.0.0", "v1.0.0", True),
            ("1.0.0", "1.0.0", False),
            ("1.0.0", "1.0.1", False),
            ("1.9.0", "1.10.0", False),
        ],
    )
    def test_numeric_ordering(self, a: str, b: str, expected: bool) -> None:
        assert is_newer(a, b) is expected

    @pytest.mark.parametrize(("a", "b"), [("latest", "1.0.0"), ("1.0.0", "beta")])
    def test_invalid_versions_raise(self, a: str, b: str) -> None:
        with pytest.raises(ValueError, match="Invalid semver"):
            is_newer(a, b)
