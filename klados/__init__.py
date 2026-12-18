"""Local Git worktree inventory and cleanup review."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("klados")
except PackageNotFoundError:
    __version__ = "0.0.0"

__all__ = ["__version__"]
