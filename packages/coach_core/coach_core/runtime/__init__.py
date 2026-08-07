"""Process-lifecycle primitives shared by every deployable service."""

from .lifecycle import DrainWindowTooShort, ShutdownGuard

__all__ = ["DrainWindowTooShort", "ShutdownGuard"]
