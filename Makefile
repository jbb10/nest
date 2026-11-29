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
# Four workers match the 4 vCPU / 16 GB GitHub runners; each worker loads Docling
# models, so more workers than cores add memory pressure without speedup.
E2E_WORKERS ?= 4
# Optional JUnit XML output path; CI sets it to publish per-test durations.
JUNIT_DIR ?=
PYTEST_REPORT = $(if $(JUNIT_DIR),--junitxml=$(JUNIT_DIR)/$(1).xml --durations=25,)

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
	uv run pytest tests/ --ignore=tests/e2e -n auto $(call PYTEST_REPORT,unit)

test-e2e:
	uv run pytest tests/e2e -m "e2e" -n $(E2E_WORKERS) --timeout=$(E2E_TIMEOUT) $(call PYTEST_REPORT,e2e)

test-all: test test-e2e

scan-secrets:
	gitleaks dir --config .gitleaks.toml -v

ci: lint format-check typecheck check-deps deptry scan-secrets test-all
