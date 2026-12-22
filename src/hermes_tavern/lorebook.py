"""Lorebook matching and prompt-module conversion for Hermes Tavern."""

from __future__ import annotations

import json
import math
import random
import re
from dataclasses import dataclass, field
from typing import Any

from hermes_tavern.importers.presets import coerce_legacy_enabled
from hermes_tavern.prompt import PromptModule
from hermes_tavern.utils import estimate_tokens


_NESTED_QUANTIFIER_RE = re.compile(
    r"\([^()]*?(?:\{\s*\d+\s*(?:,\s*\d*)?\s*\}|[+*?])\s*\)\s*(?:[+*?]|\{\s*\d+\s*(?:,\s*\d*)?\s*\})"
)
_MAX_REGEX_KEY_LENGTH = 256


@dataclass(frozen=True)
class LoreMatch:
    entry_id: str
    title: str
    matched: bool
    reason: str
    module: PromptModule | None = None
    position: str = "before_char"
    secondary_filter_reached: bool = False
    source_entry: dict[str, Any] | None = None


@dataclass(frozen=True)
class LoreMatchResult:
    matches: tuple[LoreMatch, ...]
    excluded: tuple[LoreMatch, ...]
    token_budget: int = 0
    debug: tuple[str, ...] = field(default_factory=tuple)


def display_lore_position(value: object) -> str:
    if isinstance(value, str):
        text = value.strip()
        if text:
            return text
    return "before_char"


def regex_key_rejection_reason(key: str) -> str | None:
    """Return the bounded complexity rejection reason for a regex key, if any."""
    if len(key) > _MAX_REGEX_KEY_LENGTH:
        return "regex rejected: pattern too long"
    if _NESTED_QUANTIFIER_RE.search(key):
        return "regex rejected: nested quantifier"
    return None


def effective_lore_probability(row: dict[str, Any]) -> float:
    """Return the activation probability for one lore row.

    ``_float`` still supplies the default for missing, non-numeric, and
    non-finite chances. A stored chance below 1 is ignored only when
    ``useProbability`` is exactly false.
    """
    probability = _float(row.get("probability"), 1.0)
    # Earlier imports stored the chance even when the world-info roll was off.
    if probability < 1 and stored_flag_is_false(row.get("raw_json"), "useProbability"):
        probability = 1.0
    return probability


def match_lorebook_entries(
    entries: list[dict[str, Any]],
    text: str,
    *,
    history_text: str = "",
    token_budget: int = 1200,
    rng: random.Random | None = None,
) -> LoreMatchResult:
    """Match lorebook entries against current message/history.

    This v1 matcher is deterministic by default except entries with probability
    strictly between 0 and 1, where an injectable RNG is used. Bad regex entries
    are excluded with debug reasons instead of raising.
    """
    rng = rng or random.Random(0)
    haystack = f"{history_text}\n{text}".strip()
    haystack_lower = haystack.lower()
    candidates: list[tuple[dict[str, Any], str, bool]] = []
    excluded: list[LoreMatch] = []

    for row in entries:
        entry_id = str(row.get("id") or "")
        title = str(row.get("title") or entry_id or "untitled")
        content = str(row.get("content") or "")
        enabled = coerce_legacy_enabled(row.get("enabled"))
        if enabled is None:
            enabled = bool(row.get("enabled", True))
        position = display_lore_position(row.get("position"))
        if not enabled:
            excluded.append(
                LoreMatch(entry_id, title, False, "disabled", position=position, source_entry=row)
            )
            continue
        if not content.strip():
            excluded.append(
                LoreMatch(entry_id, title, False, "empty content", position=position, source_entry=row)
            )
            continue
        probability = effective_lore_probability(row)
        if probability <= 0:
            excluded.append(
                LoreMatch(entry_id, title, False, "probability=0", position=position, source_entry=row)
            )
            continue
        matched, reason, secondary_filter_reached = _entry_matches(row, haystack, haystack_lower)
        if not matched:
            excluded.append(
                LoreMatch(
                    entry_id,
                    title,
                    False,
                    reason,
                    position=position,
                    secondary_filter_reached=secondary_filter_reached,
                    source_entry=row,
                )
            )
            continue
        if probability < 1 and rng.random() > probability:
            excluded.append(
                LoreMatch(
                    entry_id,
                    title,
                    False,
                    f"probability miss ({probability:g})",
                    position=position,
                    secondary_filter_reached=secondary_filter_reached,
                    source_entry=row,
                )
            )
            continue
        candidates.append((row, reason, secondary_filter_reached))

    candidates.sort(
        key=lambda item: (
            -_int(item[0].get("priority"), 0),
            _int(item[0].get("insertion_order"), 0),
            str(item[0].get("title") or ""),
        )
    )

    matches: list[LoreMatch] = []
    used_tokens = 0
    for row, reason, secondary_filter_reached in candidates:
        entry_id = str(row.get("id") or "")
        title = str(row.get("title") or entry_id or "untitled")
        content = str(row.get("content") or "")
        cost = estimate_tokens(content)
        position = display_lore_position(row.get("position"))
        if used_tokens + cost > token_budget:
            excluded.append(
                LoreMatch(
                    entry_id,
                    title,
                    False,
                    "token budget exceeded",
                    position=position,
                    secondary_filter_reached=secondary_filter_reached,
                    source_entry=row,
                )
            )
            continue
        used_tokens += cost
        matches.append(
            LoreMatch(
                entry_id,
                title,
                True,
                reason,
                position=position,
                module=PromptModule(
                    name=f"lore:{title}",
                    role="system",
                    content=content,
                    position=str(row.get("position") or "before_char"),
                    insertion_order=_int(row.get("insertion_order"), 0),
                    enabled=True,
                ),
                secondary_filter_reached=secondary_filter_reached,
                source_entry=row,
            )
        )

    debug = tuple(
        [_lore_match_debug_line("matched", match, match.source_entry) for match in matches]
        + [_lore_match_debug_line("excluded", match, match.source_entry) for match in excluded]
    )
    return LoreMatchResult(tuple(matches), tuple(excluded), used_tokens, debug)


def modules_from_lore_matches(result: LoreMatchResult) -> list[PromptModule]:
    return [match.module for match in result.matches if match.module is not None]


_SELECTIVE_LOGIC_LABELS = {
    0: "any",
    1: "not-all",
    2: "not-any",
    3: "all",
}


def selective_logic_label(raw: Any) -> str:
    return _SELECTIVE_LOGIC_LABELS[selective_logic(raw)]


def debug_stored_lore_keys(value: Any) -> tuple[list[str], bool]:
    """Decode stored keys for diagnostics without compiling or matching them.

    JSON ``ValueError`` falls back to empty keys. ``RecursionError`` and nested
    containers keep the matcher's invalid-nesting result. Preview keys expand at
    most two legacy JSON string wrappers.
    """
    preview_limit = 2
    decodes = 0
    current = value
    preview = value
    try:
        while isinstance(current, str):
            try:
                current = json.loads(current)
            except json.JSONDecodeError:
                return [], False
            decodes += 1
            if decodes <= preview_limit:
                preview = current
    except RecursionError:
        return [], True
    except (TypeError, ValueError):
        return [], False
    nested = isinstance(current, (list, tuple)) and any(
        isinstance(item, (list, tuple, dict)) for item in current
    )
    if nested or not isinstance(preview, list):
        return [], nested
    keys = [text for text in (str(item) for item in preview) if text.strip()]
    return keys, False


def secondary_filter_debug_suffix(
    entry: Any, reason: str, secondary_filter_reached: bool,
) -> str:
    """Return the lore-test secondary-filter suffix for one match reason."""
    if not secondary_filter_reached:
        return ""
    if reason != "invalid key nesting" and not reason.startswith((
        "key match:",
        "secondary key filter miss",
        "regex rejected:",
        "regex error:",
        "probability miss (",
        "token budget exceeded",
    )):
        return ""
    if not isinstance(entry, dict):
        return ""
    secondary, secondary_nesting_invalid = debug_stored_lore_keys(
        entry.get("secondary_keys_json")
    )
    if not secondary and not secondary_nesting_invalid:
        return ""
    if stored_flag_is_false(entry.get("raw_json"), "selective"):
        return " | secondary-filter=off"
    return f" | selective-logic={selective_logic_label(entry.get('raw_json'))}"


def _lore_match_debug_line(
    prefix: str, match: LoreMatch, entry: dict[str, Any] | None,
) -> str:
    suffix = secondary_filter_debug_suffix(
        entry, match.reason, match.secondary_filter_reached,
    )
    return f"{prefix} {match.title}: {match.reason}{suffix}"


def stored_flag_is_false(raw: Any, flag: str) -> bool:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, RecursionError):
            return False
    return isinstance(raw, dict) and raw.get(flag) is False


def _entry_matches(
    row: dict[str, Any], haystack: str, haystack_lower: str,
) -> tuple[bool, str, bool]:
    if _legacy_or(row, "constant", "always_active"):
        return True, "constant", False
    try:
        keys = _keys(row.get("keys_json") or row.get("keys"))
    except (_InvalidKeyNesting, RecursionError):
        return False, "invalid key nesting", False
    secondary_filter_reached = False
    try:
        secondary = _keys(row.get("secondary_keys_json") or row.get("secondary_keys"))
    except (_InvalidKeyNesting, RecursionError):
        if not stored_flag_is_false(row.get("raw_json"), "selective"):
            return False, "invalid key nesting", True
        secondary = ()
        secondary_filter_reached = True
    if not keys:
        return False, "no keys", False
    regex = _legacy_or(row, "regex", "use_regex")
    primary_matched, primary_detail = _any_key_matches(keys, haystack, haystack_lower, regex)
    if not primary_matched:
        if primary_detail:
            return False, primary_detail, False
        return False, "no primary key match", False
    if secondary:
        secondary_filter_reached = True
    if secondary and not stored_flag_is_false(row.get("raw_json"), "selective"):
        logic = _selective_logic(row.get("raw_json"))
        secondary_matched, secondary_detail = _secondary_keys_match(
            secondary, haystack, haystack_lower, regex, logic
        )
        if not secondary_matched:
            if secondary_detail:
                return False, secondary_detail, True
            return False, _secondary_filter_miss_reason(logic), True
    return True, f"key match: {primary_detail}", secondary_filter_reached


def _legacy_or(row: dict[str, Any], *fields: str) -> bool:
    """OR legacy serialized boolean aliases, retaining historical truthiness."""
    for field in fields:
        value = row.get(field)
        normalized = coerce_legacy_enabled(value)
        if normalized is True or (normalized is None and bool(value)):
            return True
    return False



def selective_logic(raw: Any) -> int:
    """Return a real integer selectiveLogic in 0-3, else AND-ANY.

    Booleans are rejected so ``True`` does not become logic ``1``.
    """
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, RecursionError):
            return 0
    if not isinstance(raw, dict):
        return 0
    value = raw.get("selectiveLogic")
    if isinstance(value, bool) or not isinstance(value, int) or value not in (0, 1, 2, 3):
        return 0
    return value


def _selective_logic(raw: Any) -> int:
    return selective_logic(raw)


def _secondary_filter_miss_reason(logic: int) -> str:
    if logic == 3:
        return "secondary key filter miss (all)"
    if logic == 2:
        return "secondary key filter miss (not any)"
    if logic == 1:
        return "secondary key filter miss (not all)"
    return "secondary key filter miss"


def _secondary_keys_match(
    keys: tuple[str, ...],
    haystack: str,
    haystack_lower: str,
    regex: bool,
    logic: int,
) -> tuple[bool, str]:
    """Apply selectiveLogic without inverting regex rejection or errors."""
    hits = 0
    for key in keys:
        matched, detail = _one_key_matches(key, haystack, haystack_lower, regex)
        if not matched and detail:
            return False, detail
        if matched:
            hits += 1
    if logic == 3:
        return hits == len(keys), ""
    if logic == 2:
        return hits == 0, ""
    if logic == 1:
        return hits != len(keys), ""
    return hits > 0, ""


def _one_key_matches(key: str, haystack: str, haystack_lower: str, regex: bool) -> tuple[bool, str]:
    if regex:
        rejection = regex_key_rejection_reason(key)
        if rejection is not None:
            return False, rejection
        try:
            found = re.search(key, haystack, flags=re.IGNORECASE)
        except (re.error, OverflowError, RecursionError, ValueError) as exc:
            return False, f"regex error: {exc}"
        if found:
            return True, key
        return False, ""
    if key.lower() in haystack_lower:
        return True, key
    return False, ""


def _any_key_matches(
    keys: tuple[str, ...], haystack: str, haystack_lower: str, regex: bool
) -> tuple[bool, str]:
    matched_key: str | None = None
    for key in keys:
        matched, detail = _one_key_matches(key, haystack, haystack_lower, regex)
        if not matched and detail:
            return False, detail
        if matched and matched_key is None:
            matched_key = key
            if not regex:
                return True, key
    if matched_key is not None:
        return True, matched_key
    return False, ""


class _InvalidKeyNesting(ValueError):
    """A key sequence contains another container."""


def _keys(value: Any) -> tuple[str, ...]:
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return (value,) if value.strip() else ()
        return _keys(parsed)
    if isinstance(value, (list, tuple)):
        if any(isinstance(item, (list, tuple, dict)) for item in value):
            raise _InvalidKeyNesting
        return tuple(key for key in map(str, value) if key.strip())
    return ()


def _int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _float(value: Any, default: float) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return result if math.isfinite(result) else default
