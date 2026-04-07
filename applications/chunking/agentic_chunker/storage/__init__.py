"""Storage layer: persistence and settings."""

from .persistence import generate_doc_id, list_documents, load_document, save_document
from .settings import Settings, settings

__all__ = [
    "generate_doc_id",
    "list_documents",
    "load_document",
    "save_document",
    "Settings",
    "settings",
]
