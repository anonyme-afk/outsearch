"""Search providers: free-by-default, optional commercial adapters."""

from .base import BaseProvider, ProviderResponse
from .registry import build_providers

__all__ = ["BaseProvider", "ProviderResponse", "build_providers"]
