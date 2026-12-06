from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def test_doctor_requires_every_split_model_shard(tmp_path: Path) -> None:
    project_root = Path(__file__).parents[2]
    first_shard = tmp_path / "model-00001-of-00002.gguf"
    first_shard.write_bytes(b"placeholder")
    env = os.environ | {
        "PYTHONPATH": str(project_root / "src"),
        "OA_LLM__BACKEND": "llama_cpp",
        "OA_LLM__MODEL_PATH": str(first_shard),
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
    # Exit 1 because a check failed, the way ingest and organize already report
    # trouble in their exit codes. A warning alone would still exit 0.
    assert result.returncode == 1, output
    assert "Summary model" in output
    assert "model-00002-of-00002.gguf" in output
    # The point of OA-26: not just that it is broken, but what to do about it.
    # Matched on the instruction rather than the path, because rich wraps a long
    # temp path across lines and it never appears contiguously.
    assert "Copy the missing file(s)" in output
    assert "working" in output and "failed" in output  # the summary line
