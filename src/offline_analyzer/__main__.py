"""Entry point for the `offline-analyzer` command, `python -m offline_analyzer`
and the PyInstaller executable. All three must go through `main()` so that
application errors print one line instead of a traceback."""

from rich.console import Console

from offline_analyzer.core.errors import AnalyzerError, ModelNotAvailableError
from offline_analyzer.interfaces.cli.main import app


def main() -> None:
    try:
        app()
    except AnalyzerError as exc:
        hint = ""
        if isinstance(exc, ModelNotAvailableError):
            hint = " Hint: run scripts/download_models.py or fix [llm].model_path."
        # soft_wrap keeps long paths on one line instead of wrapping at 80 columns.
        Console(stderr=True, soft_wrap=True, highlight=False).print(
            f"Error: {str(exc).rstrip('.')}.{hint}", style="red", markup=False
        )
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()
