from pathlib import Path

from offline_analyzer.ingestion.extractors.docx import DocxExtractor


def test_docx_extractor_preserves_reading_order(fixtures_dir: Path) -> None:
    result = DocxExtractor().extract(fixtures_dir / "order.docx")

    assert result.full_text == "\n".join(
        [
            "Fixture Header",
            "First paragraph",
            "Merged A | B",
            "Second paragraph",
            "Second section paragraph",
            "Fixture Footer",
        ]
    )


def test_docx_extractor_keeps_all_rows_with_a_merged_cell(fixtures_dir: Path) -> None:
    result = DocxExtractor().extract(fixtures_dir / "merged_row.docx")

    assert result.full_text == "\n".join(
        [
            "1. Intro",
            "Name | Role | Since",
            "Alice | CEO from 2024",
            "2. Conclusion",
        ]
    )
