"""Academic citability heuristics for extracted PDF passages (Stufe 2b-3).

Inspired by ClaudeCitavi v0.4.1 citability.py (MIT License, Copyright (c) 2026
Dennis Hertell; see NOTICE.md). Pure Python, zero third-party dependencies.
"""
from __future__ import annotations

import re
import unicodedata

from .safety import BridgeError

_WS_RE = re.compile(r"\s+")

# Section heading heuristics (German + English scholarly articles/books)
_ABSTRACT_RE = re.compile(
    r"(?im)^\s*(?:abstract|zusammenfassung|summary|kurzfassung)\b"
)
_MAIN_START_RE = re.compile(
    r"(?im)^\s*(?:(?:1\.?\s+|i\.?\s+)?(?:introduction|einleitung|hintergrund|background|method(?:s|ik)?|problemstellung|ueberblick|überblick))\b"
)
_REFERENCES_RE = re.compile(
    r"(?im)^\s*(?:references|bibliography|works\s+cited|literature\s+cited|literaturverzeichnis|literatur|quellenverzeichnis|schrifttum)\s*$"
)

# Secondary citation marker patterns inside or right next to a quoted passage
_SECONDARY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("numeric-bracket", re.compile(r"\[\s*\d+(?:\s*[-–,]\s*\d+)*\s*\]")),
    ("author-year", re.compile(
        r"\((?:[^()]{0,40}?\b)?[A-Z\u00C4\u00D6\u00DC][A-Za-z\u00C0-\u024F\-]{1,30}"
        r"(?:\s+(?:et\s+al\.|&\s+[A-Z][A-Za-z\u00C0-\u024F\-]+|und\s+[A-Z][A-Za-z\u00C0-\u024F\-]+))?"
        r",?\s+(?:19|20)\d{2}[a-z]?(?:[,;:]\s*[^()]{1,30})?\)"
    )),
    ("secondary-phrase", re.compile(
        r"(?i)\b(?:zitiert\s+nach|zit\.\s*nach|cited\s+in|quoted\s+in|(?-i:[Nn]ach\s+[A-Z\u00C4\u00D6\u00DC][a-z\u00DF-\u00FF]+)|vgl\.\s+[A-Z]|cf\.\s+[A-Z]|see\s+also\s+[A-Z]|s\.\s*a\.\s+[A-Z])"
    )),
    ("et-al", re.compile(r"(?i)\bet\s+al\.")),
    ("superscript-footnote", re.compile(r"[A-Za-z\u00C0-\u024F\.\,\;\!\?][\u00B9\u00B2\u00B3\u2070\u2074-\u2079]{1,3}(?:\s|$)")),
)


def _norm_ws(text: str) -> str:
    return _WS_RE.sub(" ", unicodedata.normalize("NFKC", text or "")).strip()


def _find_passage_span(full_text: str, passage: str) -> tuple[int, int] | None:
    idx = full_text.find(passage)
    if idx >= 0:
        return idx, idx + len(passage)
    norm_passage = _norm_ws(passage)
    if not norm_passage:
        return None
    # Build whitespace-collapsed regex for tolerant matching across line breaks / hyphenation.
    tokens = [re.escape(tok) for tok in norm_passage.split(" ")]
    pattern = re.compile(r"\s+".join(tokens), re.IGNORECASE)
    match = pattern.search(full_text)
    if match:
        return match.start(), match.end()
    return None


def _classify_section(full_text: str, pos: int) -> str:
    ref_matches = list(_REFERENCES_RE.finditer(full_text))
    if ref_matches and pos >= ref_matches[-1].start():
        return "references_or_bibliography"

    abs_match = _ABSTRACT_RE.search(full_text)
    main_match = _MAIN_START_RE.search(full_text)
    if abs_match is not None:
        if main_match is not None and abs_match.start() <= pos < main_match.start():
            return "front_matter_or_abstract"
        if main_match is None and abs_match.start() <= pos < abs_match.start() + 2500:
            return "front_matter_or_abstract"
    if main_match is not None and pos < main_match.start() and main_match.start() < len(full_text) * 0.35:
        return "front_matter_or_abstract"
    return "main_text"


def check_citability(full_text: str, passage: str) -> dict:
    """Analyze whether a passage in extracted PDF text is directly citable (main text, no secondary citation)."""
    if type(full_text) is not str or not full_text.strip() or len(full_text) > 2_000_000:
        raise BridgeError("invalid-citability-text")
    if type(passage) is not str or not passage.strip() or len(passage) > 50_000:
        raise BridgeError("invalid-citability-passage")

    span = _find_passage_span(full_text, passage)
    found = span is not None
    if span is not None:
        start, end = span
        section = _classify_section(full_text, start)
        # Inspect the passage plus a small trailing window (e.g. footnote/citation right at sentence end).
        inspect_window = full_text[max(0, start - 20):min(len(full_text), end + 60)]
    else:
        section = "unknown"
        inspect_window = passage

    markers: list[str] = []
    seen: set[str] = set()
    for kind, pattern in _SECONDARY_PATTERNS:
        for m in pattern.finditer(inspect_window):
            token = f"{kind}: {m.group(0).strip()}"
            if token not in seen:
                seen.add(token)
                markers.append(token)
            if len(markers) >= 20:
                break
        if len(markers) >= 20:
            break

    in_main_text = section == "main_text"
    has_secondary = len(markers) > 0
    citable_directly = found and in_main_text and not has_secondary

    if not found:
        recommendation = (
            "Textstelle wurde im uebergebenen Volltext nicht eindeutig gefunden. "
            "Bitte Seitenbereich und Wortlaut direkt im PDF pruefen."
        )
    elif section == "references_or_bibliography":
        recommendation = (
            "Textstelle liegt im Literaturverzeichnis, nicht im Haupttext. "
            "Nicht als eigenes Zitat dieser Quelle verwenden."
        )
    elif section == "front_matter_or_abstract":
        recommendation = (
            "Textstelle liegt im Abstract oder Vorspann. "
            "Fuer wissenschaftliche Belege moeglichst die entsprechende Stelle im Haupttext zitieren."
        )
    elif has_secondary:
        recommendation = (
            "Textstelle enthaelt Hinweise auf Sekundaerzitate/Fussnoten. "
            "Bitte die Primaerquelle pruefen und moeglichst direkt zitieren."
        )
    else:
        recommendation = (
            "Textstelle liegt im Haupttext ohne erkennbare Sekundaerzitat-Marker "
            "(Heuristik — endgueltige fachliche Pruefung bleibt beim Nutzer)."
        )

    return {
        "found_in_text": found,
        "section": section,
        "in_main_text": in_main_text,
        "has_secondary_citations": has_secondary,
        "secondary_markers": markers,
        "citable_directly": citable_directly,
        "recommendation": recommendation,
    }
