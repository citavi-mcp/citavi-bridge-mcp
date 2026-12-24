"""Modular MCP toolset selection via CITAVI_MCP_TOOLSETS (Stufe 2b-3).

Default when CITAVI_MCP_TOOLSETS is unset or empty is ("core",), keeping exact
backward compatibility with Stufe 2a (only the five core read-only tools).
Aliases ("all-readonly" and "all") expand ONLY the read-only toolsets; enabling
the "write" toolset ALWAYS requires the explicit literal token "write" here AND
an authorized Cloud write_mode in machine.json (strict double gate).
"""
from __future__ import annotations

from collections.abc import Mapping
import os

from .safety import BridgeError

VALID_TOOLSETS: tuple[str, ...] = (
    "core",
    "search",
    "knowledge",
    "analysis",
    "pdf",
    "semantic",
    "write",
)
READONLY_TOOLSETS: tuple[str, ...] = (
    "core",
    "search",
    "knowledge",
    "analysis",
    "pdf",
    "semantic",
)
INDEX_TOOLSETS: frozenset[str] = frozenset({"search", "knowledge", "analysis", "semantic"})
ENV_VAR_NAME = "CITAVI_MCP_TOOLSETS"
UNKNOWN_TOOLSET_WARNING = (
    "Im Feld «Werkzeuggruppen (optional)» steht eine ungültige Angabe. Deshalb sind nur die Grundwerkzeuge (core) aktiv. "
    "Trage für Suche und Prüflisten search,analysis ein und schalte die Erweiterung danach aus und wieder ein. "
    "Gültig sind core, search, knowledge, analysis, pdf, semantic, write und all-readonly, getrennt durch Kommas."
)


def parse_toolsets(raw: str | None = None, *, env: Mapping[str, str] | None = None) -> tuple[str, ...]:
    """Parse CITAVI_MCP_TOOLSETS strictly (fail closed on unknown tokens).

    Neither "all-readonly" nor "all" enables "write"; planned write tools require
    the explicit literal token "write" (e.g. "write" or "all-readonly,write").
    """
    if raw is None:
        source = os.environ if env is None else env
        raw = source.get(ENV_VAR_NAME, "")
    if type(raw) is not str:
        raise BridgeError("invalid-toolset-configuration")
    cleaned = raw.strip()
    if not cleaned:
        return ("core",)

    selected: set[str] = {"core"}
    for part in cleaned.split(","):
        token = part.strip().lower()
        if not token:
            raise BridgeError("invalid-toolset-configuration")
        if token in ("all-readonly", "all"):
            selected.update(READONLY_TOOLSETS)
        elif token in VALID_TOOLSETS:
            selected.add(token)
        else:
            raise BridgeError("invalid-toolset-configuration")

    return tuple(name for name in VALID_TOOLSETS if name in selected)


def resolve_toolsets(raw: str | tuple[str, ...] | list[str] | None = None) -> tuple[tuple[str, ...], str | None]:
    """Toolsets for a starting server and a warning. An invalid setting leaves only core, whatever else it names."""
    try:
        return parse_toolsets(raw if raw is None or isinstance(raw, str) else ",".join(raw)), None
    except BridgeError:
        return ("core",), UNKNOWN_TOOLSET_WARNING
