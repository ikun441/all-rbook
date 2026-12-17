"""Browser-backed adapters for supported social platforms."""

from all_rbook.domain.schemas import Platform
from all_rbook.platforms.adapters import get_adapter
from all_rbook.platforms.base import PlatformAdapter, PlatformOperationError

__all__ = ["Platform", "PlatformAdapter", "PlatformOperationError", "get_adapter"]
