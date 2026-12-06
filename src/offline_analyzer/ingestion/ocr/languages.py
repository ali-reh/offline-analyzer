"""Which languages the OCR model reads.

OCR here is a vision model (`llm.ollama_vision_model`), and `ocr.languages` is a hint
in its prompt, not a pack to install -- so a language is only worth offering, and only
honest to report as "reading", if the model reads it. Qwen documents its VL models as
reading English, Chinese, most European languages, Japanese, Korean, Arabic and
Vietnamese; "most European languages" is not a list, so those below are the common
ones. Persian and Urdu share Arabic's script and are read with it, less surely.
"""

from __future__ import annotations

QWEN_VL_LANGUAGES: tuple[str, ...] = (
    "Arabic",
    "Chinese",
    "Croatian",
    "Czech",
    "Danish",
    "Dutch",
    "English",
    "Finnish",
    "French",
    "German",
    "Greek",
    "Hungarian",
    "Italian",
    "Japanese",
    "Korean",
    "Norwegian",
    "Persian",
    "Polish",
    "Portuguese",
    "Romanian",
    "Russian",
    "Spanish",
    "Swedish",
    "Turkish",
    "Ukrainian",
    "Urdu",
    "Vietnamese",
)

#: Model-name prefixes (Ollama tags) the list above is known for.
_QWEN_VL = ("qwen2.5vl", "qwen2.5-vl", "qwen2-vl", "qwen2vl", "qwen3-vl", "qwen3vl")


def languages_read_by(model: str) -> tuple[str, ...] | None:
    """The languages `model` reads, or None for a model this app has no list for --
    then nothing can be claimed either way."""
    name = model.casefold().split("/")[-1]
    return QWEN_VL_LANGUAGES if name.startswith(_QWEN_VL) else None
