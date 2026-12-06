class AnalyzerError(Exception):
    """Base class for all application errors."""


class UnsupportedFileTypeError(AnalyzerError):
    pass


class TemplateNotFoundError(AnalyzerError):
    """No template, or more than one, answers to what was asked for."""


class ProjectNotFoundError(AnalyzerError):
    """No fill project, or more than one, answers to what was asked for."""


class NotApprovedError(AnalyzerError):
    """A project that is not approved, asked to do what only an approved one may:
    be generated (TF11), or approved while a required field is still open."""


class ConversionError(AnalyzerError):
    """A document could not be converted (DOCX to PDF): no converter here, or it
    failed on this file. The message says which, and how to fix it."""


class ExtractionError(AnalyzerError):
    pass


class ProtectedDocumentError(ExtractionError):
    """The file is encrypted and the password was missing or wrong.

    Separate from every other extraction failure because it is not a broken file:
    the import reports it and carries on, and the same file succeeds once a password
    is supplied.
    """


class ConfigurationError(AnalyzerError):
    """config/*.toml, .env or OA_* variables hold a value the app cannot run with."""


class ModelNotAvailableError(AnalyzerError):
    """A configured model file or backend is missing (common on first offline run)."""


class GraphUnavailableError(AnalyzerError):
    """Neo4j is disabled or unreachable; entity features degrade gracefully."""


class SavedSearchesUnavailable(AnalyzerError):
    """This build has no saved-search storage. Searching itself still works."""


class EntitySearchUnavailable(AnalyzerError):
    """Searching inside an entity needs the search service, which this build lacks."""
