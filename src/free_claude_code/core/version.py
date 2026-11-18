"""Canonical installed Dipo Code package version."""

from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as distribution_version

_DISTRIBUTION_NAMES = ("dipo-claude-code", "free-claude-code")
_UNKNOWN_VERSION = "0+unknown"


def package_version() -> str:
    """Return installed metadata, or an explicit source-only fallback."""
    for dist_name in _DISTRIBUTION_NAMES:
        try:
            return distribution_version(dist_name)
        except PackageNotFoundError:
            continue
    return _UNKNOWN_VERSION
