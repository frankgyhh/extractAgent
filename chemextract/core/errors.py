"""Application-level exceptions.

External libraries raise many unrelated exception types. These small domain
exceptions give the API and workflow layers a stable error vocabulary without
hiding the original exception, which should be preserved as ``__cause__``.
"""


class ChemExtractError(Exception):
    """Base class for expected ChemExtract failures."""


class ConfigurationError(ChemExtractError):
    """Raised when required application configuration is invalid or missing."""


class DocumentProcessingError(ChemExtractError):
    """Raised when a document cannot be parsed or normalized."""


class RetrievalError(ChemExtractError):
    """Raised when indexing or evidence retrieval fails."""


class IndexVersionMismatchError(RetrievalError):
    """Raised when a task reads an index built from a different document version."""


class AgentExecutionError(ChemExtractError):
    """Raised when an Agent workflow cannot reach a valid terminal state."""


class CatalystRequiredError(AgentExecutionError):
    """Raised when a catalytic experiment cannot be anchored to catalyst evidence."""


class PersistenceError(ChemExtractError):
    """Raised when durable state violates an identity or transaction boundary."""


class PersistenceConflictError(PersistenceError):
    """Raised when an idempotent durable identity has conflicting content."""


class RuntimeStateError(ChemExtractError):
    """Raised when transient queue, cache, lock, or checkpoint state is unavailable."""


class ExportError(ChemExtractError):
    """Raised when a derived JSON or Excel result artifact cannot be generated."""
