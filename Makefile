# The venv keeps its tools in Scripts/ on Windows and bin/ everywhere else. Tools run
# through the venv's python (-m) rather than their launchers: a launcher keeps the
# python path it was installed with, and a venv that is copied or moved breaks them.
ifeq ($(OS),Windows_NT)
PY ?= python
BIN := .venv/Scripts
else
PY ?= python3.12
BIN := .venv/bin
endif

.PHONY: venv install lint typecheck test test-all build clean eval eval-baseline eval-gate export-dataset compare-models

venv:
	$(PY) -m venv .venv

install:
	$(BIN)/python -m pip install -e ".[all,dev]"

lint:
	$(BIN)/python -m ruff check src tests
	$(BIN)/python -m ruff format --check src tests

typecheck:
	$(BIN)/python -m mypy src

test:
	$(BIN)/python -m pytest -m "not integration"

test-all:
	$(BIN)/python -m pytest

build:
	$(BIN)/python -m PyInstaller packaging/pyinstaller/offline_analyzer.spec --noconfirm

clean:
	rm -rf build dist .pytest_cache .mypy_cache .ruff_cache

# The chat regression gate (trainplan.md Phase 5). Not part of `test`: it needs the
# chat model on the GPU, takes minutes, and a model's answers are not deterministic.
eval:
	$(BIN)/python scripts/eval_chat.py

eval-baseline:
	$(BIN)/python scripts/eval_chat.py --save-baseline

eval-gate:
	$(BIN)/python scripts/eval_chat.py --gate

# What saved answers recorded, as training files (trainplan.md Phase 8). Reads the
# active library and loads no model.
export-dataset:
	$(BIN)/python scripts/export_dataset.py

# Chat models side by side on the evaluation set (trainplan.md Phase 9):
# make compare-models MODELS="qwen3:8b qwen3:14b"
compare-models:
	$(BIN)/python scripts/compare_models.py $(MODELS)
