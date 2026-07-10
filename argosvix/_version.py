"""Single source of truth for the SDK version: the installed package metadata.

[project].version in pyproject.toml is the only authoritative version; at runtime it
is read via importlib.metadata. By never keeping a second version number (a hardcoded
__version__ or a User-Agent literal), version drift is structurally impossible.
When running from source without an installed package, "0+unknown" is returned
(we never fabricate a release number).
"""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _pkg_version


def get_version() -> str:
    try:
        return _pkg_version("argosvix")
    except PackageNotFoundError:
        return "0+unknown"
