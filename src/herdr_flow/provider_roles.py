from __future__ import annotations

from pathlib import Path


PROVIDER_ROLES = (
    "analyzer",
    "developer",
    "reviewer",
    "tester",
    "committer",
)
PROVIDER_ROLE_SET = frozenset(PROVIDER_ROLES)
_SOURCE_WRITABLE_ROLES = frozenset({"developer"})


def source_authority_is_valid(
    *,
    role: str,
    source_roots: tuple[Path, ...],
    writable_roots: tuple[Path, ...],
) -> bool:
    """Return whether a role's writable roots preserve source authority."""

    if role not in PROVIDER_ROLE_SET or not source_roots:
        return False
    source_is_broadly_writable = any(
        source == writable or source.is_relative_to(writable)
        for source in source_roots
        for writable in writable_roots
    )
    source_has_exact_writable_path = any(
        writable.is_relative_to(source) and writable != source
        for source in source_roots
        for writable in writable_roots
    )
    if role in _SOURCE_WRITABLE_ROLES:
        return not source_is_broadly_writable and source_has_exact_writable_path
    return not source_is_broadly_writable and not source_has_exact_writable_path
