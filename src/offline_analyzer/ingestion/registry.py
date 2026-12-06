"""Maps a FileType to the extractor that handles it."""

from __future__ import annotations

from collections.abc import Iterable

from offline_analyzer.core.errors import UnsupportedFileTypeError
from offline_analyzer.core.models import FileType
from offline_analyzer.core.ports import TextExtractor


class ExtractorRegistry:
    def __init__(self, extractors: Iterable[TextExtractor] = ()) -> None:
        self._by_type: dict[FileType, TextExtractor] = {}
        for extractor in extractors:
            self.register(extractor)

    def register(self, extractor: TextExtractor) -> None:
        for file_type in extractor.file_types:
            self._by_type[file_type] = extractor

    def for_type(self, file_type: FileType) -> TextExtractor:
        try:
            return self._by_type[file_type]
        except KeyError:
            raise UnsupportedFileTypeError(file_type) from None
