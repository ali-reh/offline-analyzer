"""Download the GGUF models into models/ (run on a machine with internet access).

pip install huggingface_hub
python scripts/download_models.py
"""

from pathlib import Path

MODELS = [
    ("Qwen/Qwen2.5-7B-Instruct-GGUF", "qwen2.5-7b-instruct-q4_k_m*.gguf"),
    ("Qwen/Qwen3-Embedding-0.6B-GGUF", "*Q8_0.gguf"),
]


def main() -> None:
    from huggingface_hub import snapshot_download

    target = Path(__file__).resolve().parents[1] / "models"
    for repo_id, pattern in MODELS:
        print(f"-> {repo_id} ({pattern})")
        snapshot_download(repo_id=repo_id, allow_patterns=[pattern], local_dir=target)
    print(
        f"Done. Check that file names match [llm] / [embeddings] in config/default.toml: {target}"
    )


if __name__ == "__main__":
    main()
