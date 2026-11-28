# Makefile - single source of truth for all repo operations
# Usage: make <target>
#
# Targets:
#   lint         - Run ruff linter
#   format-check - Verify code formatting
#   format       - Auto-format code
#   typecheck    - Run pyright strict mode
#   check-deps   - Verify direct dependency ranges agree with uv.lock
#   deptry       - Verify nest imports only declared dependencies
#   test         - Run unit/integration tests (excludes e2e)
#   test-e2e     - Run end-to-end tests (requires Docling models)
#   test-all     - Run all tests
#   scan-secrets - Run gitleaks secret scanner on full repo
#   ci           - Full local validation suite (matches GitHub Actions CI)
#
# Releases are cut automatically by release-please in CI - there is no local
# release target. See CONTRIBUTING.md.

.PHONY: lint format-check format typecheck check-deps deptry test test-e2e test-all scan-secrets ci

E2E_TIMEOUT ?= 60
E2E_WORKERS ?= auto

lint:
	uv run ruff check .

format-check:
	uv run ruff format --check .

format:
	uv run ruff format .

typecheck:
	uv run pyright

check-deps:
	uv run python scripts/check_dependency_ranges.py

deptry:
	uv run deptry src

test:
	uv run pytest tests/ --ignore=tests/e2e -n auto

test-e2e:
	uv run pytest tests/e2e -m "e2e" -n $(E2E_WORKERS) --timeout=$(E2E_TIMEOUT)

test-all: test test-e2e

scan-secrets:
	gitleaks dir --config .gitleaks.toml -v

ci: lint format-check typecheck check-deps deptry scan-secrets test-all
