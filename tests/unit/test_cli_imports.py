from __future__ import annotations

import os
import subprocess
import sys
import tomllib
from pathlib import Path


def test_cli_help_does_not_require_extract_extra() -> None:
    project_root = Path(__file__).parents[2]
    script = """
import runpy
import sys

sys.modules["docx"] = None
sys.modules["pymupdf"] = None
sys.argv = ["offline-analyzer", "--help"]
runpy.run_module("offline_analyzer", run_name="__main__")
"""
    env = os.environ | {"PYTHONPATH": str(project_root / "src")}

    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=project_root,
        env=env,
        capture_output=True,
        text=True,
        # The CLI emits UTF-8 so Arabic survives redirection; decode it as such.
        encoding="utf-8",
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "Analyze, summarize, organize and search documents" in result.stdout


def test_cli_reports_missing_model_without_traceback() -> None:
    project_root = Path(__file__).parents[2]
    env = os.environ | {
        "PYTHONPATH": str(project_root / "src"),
        "OA_LLM__BACKEND": "llama_cpp",
        "OA_LLM__MODEL_PATH": "models/definitely-missing.gguf",
    }

    result = subprocess.run(
        [sys.executable, "-m", "offline_analyzer", "summarize", "README.md"],
        cwd=project_root,
        env=env,
        capture_output=True,
        text=True,
        # The CLI emits UTF-8 so Arabic survives redirection; decode it as such.
        encoding="utf-8",
        check=False,
    )

    output = result.stdout + result.stderr
    assert result.returncode == 2
    assert "Error: LLM weights not found:" in output
    assert "scripts/download_models.py" in output
    assert "Traceback" not in output
    assert len(output.strip().splitlines()) == 1, output


def test_cli_reports_bad_configuration_in_one_line() -> None:
    project_root = Path(__file__).parents[2]
    env = os.environ | {
        "PYTHONPATH": str(project_root / "src"),
        "OA_PROCESSING__CHUNK_SIZE_TOKENS": "4096",
    }

    result = subprocess.run(
        [sys.executable, "-m", "offline_analyzer", "system", "doctor"],
        cwd=project_root,
        env=env,
        capture_output=True,
        text=True,
        # The CLI emits UTF-8 so Arabic survives redirection; decode it as such.
        encoding="utf-8",
        check=False,
    )

    output = result.stdout + result.stderr
    assert result.returncode == 2
    assert "Invalid configuration" in output
    assert "chunk_size_tokens" in output
    assert len(output.strip().splitlines()) == 1, output


def test_installed_command_goes_through_error_handler() -> None:
    """The `offline-analyzer` command must start at `__main__.main`, not at the Typer app,
    or errors skip the handler and print a traceback."""
    project_root = Path(__file__).parents[2]
    with (project_root / "pyproject.toml").open("rb") as fh:
        scripts = tomllib.load(fh)["project"]["scripts"]

    assert scripts["offline-analyzer"] == "offline_analyzer.__main__:main"
