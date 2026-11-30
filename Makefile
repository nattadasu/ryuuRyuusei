.DEFAULT_GOAL := help

SHELL := /usr/bin/env bash
UV := $(shell command -v uv 2>/dev/null)
VENV_DIR := .venv
VENV_PY := $(VENV_DIR)/bin/python

ifeq ($(wildcard $(VENV_PY)),$(VENV_PY))
	PYTHON := $(VENV_PY)
	RUFF := $(VENV_DIR)/bin/ruff
	COVERAGE := $(VENV_DIR)/bin/coverage
	JURIGGED := $(VENV_DIR)/bin/jurigged
else ifneq ($(UV),)
	PYTHON := $(UV) run python
	RUFF := $(UV) run ruff
	COVERAGE := $(UV) run coverage
	JURIGGED := $(UV) run jurigged
else
	PYTHON := python3
	RUFF := ruff
	COVERAGE := coverage
	JURIGGED := jurigged
endif

TEST ?= tests/test_interactions_patches.py

.PHONY: help setup venv deps deps-dev deps-upgrade env \
	firstrun oobe-db oobe-nekomimi oobe-mal oobe-anilist backup-import \
	run start dev \
	test test-file coverage lint format format-check check \
	clean clean-venv

help: ## Show available targets
	@echo "RyuuRyuusei Workflow Makefile"
	@echo ""
	@echo "Usage: make <target>"
	@echo ""
	@awk 'BEGIN {FS = ":.*##"} /^[a-zA-Z0-9_-]+:.*##/ { printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2 }' $(MAKEFILE_LIST)

# --- Setup & Dependencies ---

setup: ## Run full guided setup script (./setup.sh)
	./setup.sh

venv: ## Create local .venv virtual environment
	@if [ -n "$(UV)" ]; then \
		$(UV) venv $(VENV_DIR); \
	else \
		python3 -m venv $(VENV_DIR); \
	fi

deps: ## Install runtime dependencies only
	@if [ -n "$(UV)" ]; then \
		$(UV) sync --no-dev; \
	else \
		$(PYTHON) -m pip install -r requirements.txt; \
	fi

deps-dev: ## Install runtime and development dependencies
	@if [ -n "$(UV)" ]; then \
		$(UV) sync; \
	else \
		$(PYTHON) -m pip install -r requirements-dev.txt; \
	fi

deps-upgrade: ## Upgrade dependencies (uv lock/sync or pip)
	@if [ -n "$(UV)" ]; then \
		$(UV) sync --upgrade; \
	else \
		$(PYTHON) -m pip install --upgrade -r requirements.txt; \
	fi

env: ## Create .env from .env.example if missing
	@if [ ! -f .env ]; then \
		cp .env.example .env && echo "Created .env from .env.example"; \
	else \
		echo ".env already exists, skipping."; \
	fi

# --- First Run / OOBE ---

firstrun: ## Run full first-time setup (firstRun.py)
	$(PYTHON) firstRun.py

oobe-db: ## Initialize/migrate the local database
	$(PYTHON) -m modules.oobe.migrate

oobe-nekomimi: ## Fetch Nekomimi dataset
	$(PYTHON) -m modules.oobe.getNekomimi

oobe-mal: ## Index MyAnimeList data from AnimeAPI
	$(PYTHON) -m modules.oobe.malIndexer

oobe-anilist: ## Configure AniList OAuth token
	$(PYTHON) -m modules.oobe.anilistAuth

backup-import: ## Import an encrypted backup (import_backup.py)
	$(PYTHON) import_backup.py

# --- Running ---

run: ## Run the bot directly (main.py)
	$(PYTHON) main.py

start: ## Run the bot via ./run_bot (git pull, deps check, DNS wait)
	./run_bot

dev: ## Run the bot with jurigged hot-reloading
	$(JURIGGED) -v main.py

# --- Testing & Quality ---

test: ## Run all unit tests
	$(PYTHON) -m unittest discover -s tests -v

test-file: ## Run a specific test file (e.g. make test-file TEST=tests/test_database.py)
	$(PYTHON) -m unittest $(TEST) -v

coverage: ## Run tests with coverage and print report
	$(COVERAGE) run -m unittest discover -s tests
	$(COVERAGE) report -m

lint: ## Run ruff linter
	$(RUFF) check .

format: ## Format code with ruff
	$(RUFF) format .

format-check: ## Check code formatting without modifying files
	$(RUFF) format --check .

check: lint format-check test ## Run lint, format-check, and tests

# --- Maintenance ---

clean: ## Remove cache and coverage artifacts
	rm -rf .ruff_cache .pytest_cache .coverage
	find . -type d -name "__pycache__" -not -path "./.venv/*" -exec rm -rf {} +

clean-venv: ## Remove the .venv virtual environment
	rm -rf $(VENV_DIR)
