"""Lorebook commands for Hermes Tavern runtime."""

from __future__ import annotations

import json
import math
import tempfile
from pathlib import Path
from typing import Any

from hermes_tavern.commands import RPCommand
from hermes_tavern.hermes_home import get_hermes_home
from hermes_tavern.identity import session_key_from_event
from hermes_tavern.import_policy import resolve_import_path
from hermes_tavern.importers.lorebooks import import_lorebook_file
from hermes_tavern.importers.presets import coerce_legacy_enabled
from hermes_tavern.lorebook import (
    display_lore_position,
    effective_lore_probability,
    match_lorebook_entries,
    regex_key_rejection_reason,
    selective_logic,
    stored_flag_is_false,
)

from hermes_tavern.runtime_utils import mobile_preview


_SELECTIVE_LOGIC_LABELS = {
    0: "any",
    1: "not-all",
    2: "not-any",
    3: "all",
}


def _selective_logic_label(raw: Any) -> str:
    return _SELECTIVE_LOGIC_LABELS[selective_logic(raw)]


def _secondary_filter_test_suffix(
    entry: Any, reason: str, secondary_filter_reached: bool,
) -> str:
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
    secondary, secondary_nesting_invalid = _debug_stored_lore_keys(
        entry.get("secondary_keys_json")
    )
    if not secondary and not secondary_nesting_invalid:
        return ""
    if stored_flag_is_false(entry.get("raw_json"), "selective"):
        return " | secondary-filter=off"
    return f" | selective-logic={_selective_logic_label(entry.get('raw_json'))}"


def _parse_ref_limit_page(args: list[str], *, default_limit: int, max_limit: int) -> tuple[str, int, int] | None:
    """Parse `<ref> [limit] [page]` while allowing spaces in ref names."""
    parts = list(args)
    page = 1
    limit = default_limit
    try:
        if len(parts) >= 3 and parts[-1].isdecimal() and parts[-2].isdecimal():
            page = max(1, int(parts.pop()))
            limit = max(1, min(max_limit, int(parts.pop())))
        elif len(parts) >= 2 and parts[-1].isdecimal():
            limit = max(1, min(max_limit, int(parts.pop())))
    except ValueError:
        return None
    return " ".join(parts).strip(), limit, page


def _lorebook_not_found(ref: str) -> str:
    if ref.strip().lower() == "last":
        return "No lorebook has been imported yet. Import a lorebook first: /rp lore import <file>"
    return f"Lorebook not found: {ref}"


def lore_command(runtime: Any, command: RPCommand, event: Any) -> str:
    subcommand = command.args[0].lower() if command.args else "list"
    if subcommand == "import":
        return runtime._lore_import(command, event)
    if subcommand == "list":
        return runtime._lore_list()
    if subcommand == "inspect":
        return runtime._lore_inspect(command)
    if subcommand == "use":
        return runtime._lore_use(command, event)
    if subcommand == "export":
        return lore_export(runtime, command)
    if subcommand == "clear":
        return lore_clear(runtime, event)
    if subcommand == "enable":
        return lore_set_entry_enabled(runtime, command, event, enabled=True)
    if subcommand == "disable":
        return lore_set_entry_enabled(runtime, command, event, enabled=False)
    if subcommand == "test":
        return runtime._lore_test(command, event)
    if subcommand == "debug":
        return runtime._lore_debug(event)
    return (
        "Usage: /rp lore import <file> | /rp lore list | /rp lore inspect <lorebook> | "
        "/rp lore use <lorebook> | /rp lore export <lorebook> | /rp lore clear | "
        "/rp lore enable <entry> | /rp lore disable <entry> | /rp lore test <message> | /rp lore debug"
    )


def _safe_lore_keys(value: Any, *, for_export: bool = False) -> list[str]:
    inspection_decodes_left = 2  # Stored JSON array plus one legacy string wrapper.
    while isinstance(value, str) and (for_export or inspection_decodes_left):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            if for_export and value.strip():
                return [value]
            return []
        except (TypeError, ValueError, RecursionError):
            return []
        inspection_decodes_left -= 1
    if not isinstance(value, list):
        return []
    if not for_export and any(isinstance(item, (list, tuple, dict)) for item in value):
        return []
    keys = [str(item) for item in value]
    if for_export:
        return keys
    return [key for key in keys if key.strip()]


def _as_bool(value: Any) -> bool:
    """Unknown flags default to False."""
    return coerce_legacy_enabled(value) is True


def _as_status_bool(value: Any) -> bool:
    normalized = coerce_legacy_enabled(value)
    return normalized if normalized is not None else bool(value)


def _as_number(value: Any, default: int | float) -> int | float:
    # SQLite may round a negative out-of-range integer to its minimum as a REAL.
    # The exact minimum is preserved when SQLite returns it as an integer.
    if isinstance(default, int) and isinstance(value, float):
        if not -(2**63) < value < 2**63:
            return default
    try:
        number = int(value) if isinstance(default, int) else float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if isinstance(number, int) and not -(2**63) <= number < 2**63:
        return default
    if isinstance(number, float) and not math.isfinite(number):
        return default
    return number


def _display_insertion_order(value: Any) -> int:
    order = _as_number(value, 0)
    return order if isinstance(order, int) else 0


def _preview_lore_keys(keys: list[Any], limit: int = 3) -> list[str]:
    """Slice first and fold each displayed activation key onto one line."""
    previews: list[str] = []
    for key in keys[:limit]:
        raw_key = "" if key is None else str(key)
        previews.append(mobile_preview(raw_key, len(raw_key)))
    return previews


def _lorebook_export_filename(lorebook_id: Any) -> str:
    safe = "".join(
        char if char.isalnum() or char in {"-", "_", "."} else "_"
        for char in str(lorebook_id)
    ).strip("._-")
    return f"lorebook_{safe or 'unknown'}.json"


def _coerce_lorebook_raw_payload(lorebook: dict[str, Any]) -> dict[str, Any] | None:
    raw_json = lorebook.get("raw_json")
    if isinstance(raw_json, dict):
        return raw_json
    if isinstance(raw_json, str):
        try:
            parsed = json.loads(raw_json)
        except (TypeError, ValueError, json.JSONDecodeError, RecursionError):
            return None
        return parsed if isinstance(parsed, dict) else None
    return None


def _normalize_lorebook_payload(lorebook: dict[str, Any], entries: list[dict[str, Any]]) -> dict[str, Any]:
    normalized_entries = []
    entry_id_prefix = f"{lorebook['id']}:"
    for row in entries:
        entry = {
            "title": row.get("title", ""),
            "content": row.get("content", ""),
            "keys": _safe_lore_keys(row.get("keys_json"), for_export=True),
            "secondary_keys": _safe_lore_keys(row.get("secondary_keys_json"), for_export=True),
            "enabled": _as_bool(row.get("enabled")),
            "constant": _as_bool(row.get("constant")),
            "regex": _as_bool(row.get("regex")),
            "position": row.get("position", ""),
            "insertion_order": _as_number(row.get("insertion_order"), 0),
            "priority": _as_number(row.get("priority"), 0),
            "probability": _as_number(row.get("probability"), 1.0),
        }
        stored_id = row.get("id")
        if isinstance(stored_id, str) and stored_id.startswith(entry_id_prefix):
            source_id = stored_id.removeprefix(entry_id_prefix)
            if source_id:
                entry["id"] = source_id
        raw = row.get("raw_json")
        if stored_flag_is_false(raw, "selective"):
            entry["selective"] = False
        else:
            entry["selectiveLogic"] = selective_logic(raw)
        if stored_flag_is_false(raw, "useProbability"):
            entry["useProbability"] = False
        normalized_entries.append(entry)
    return {
        "name": lorebook.get("name", ""),
        "source": lorebook.get("source", ""),
        "entries": normalized_entries,
    }


def lore_export(runtime: Any, command: RPCommand) -> str:
    if len(command.args) < 2:
        return "Usage: /rp lore export <lorebook>"
    lore_ref = " ".join(command.args[1:]).strip()
    if not lore_ref:
        return "Usage: /rp lore export <lorebook>"

    lorebook = runtime.store.get_lorebook(lore_ref)
    if lorebook is None:
        return _lorebook_not_found(lore_ref)

    payload = _coerce_lorebook_raw_payload(lorebook)
    payload_bytes = None
    if payload is not None:
        try:
            payload_bytes = json.dumps(
                payload, ensure_ascii=False, indent=2, allow_nan=False,
            ).encode("utf-8")
        except (ValueError, TypeError, RecursionError):
            payload_bytes = None
    if payload_bytes is None:
        entries = runtime.store.list_lorebook_entries(lorebook["id"])
        payload = _normalize_lorebook_payload(lorebook, entries)
        payload_bytes = json.dumps(
            payload, ensure_ascii=False, indent=2, allow_nan=False,
        ).encode("utf-8")
    export_dir = get_hermes_home() / "plugins" / "hermes-tavern" / "exports" / "lorebooks"
    export_dir.mkdir(parents=True, exist_ok=True)
    export_path = export_dir / _lorebook_export_filename(lorebook["id"])
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, dir=export_dir) as temp_file:
            temp_path = Path(temp_file.name)
            temp_file.write(payload_bytes)
        temp_path.replace(export_path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)

    return f"Lorebook exported as JSON.\nfile: {export_path}\nMEDIA:\"{export_path}\""


def lore_import(runtime: Any, command: RPCommand, event: Any) -> str:
    explicit_value = " ".join(command.args[1:]) if len(command.args) >= 2 else None
    decision = resolve_import_path(
        event,
        explicit_value,
        label="lore",
        suffixes={".json"},
        usage="Usage: /rp lore import <file.json>",
        attach_tip="a .json ST lorebook",
    )
    if decision.error:
        return decision.error
    path = decision.value
    assert path is not None
    try:
        lorebook = import_lorebook_file(path)
    except (FileNotFoundError, NotADirectoryError):
        return f"Lorebook file not found: {path}"
    except UnicodeDecodeError:
        return "Lorebook import failed: save the file as UTF-8 and try again."
    except json.JSONDecodeError as exc:
        return f"Lorebook import failed: invalid JSON at line {exc.lineno}, column {exc.colno}."
    except RecursionError:
        return "Lorebook import failed: JSON is nested too deeply. Reduce nesting and try again."
    except ValueError as exc:
        return f"Lorebook import failed: {exc}"
    except OSError:
        return "Lorebook import failed: unable to read the file."
    lorebook_id = runtime.store.save_lorebook(lorebook)
    runtime.store.set_last_lorebook(lorebook_id)
    display_name = mobile_preview(lorebook.name, len(lorebook.name)) or "untitled"
    return (
        f"Imported ST lorebook: {display_name}\n"
        f"id: {lorebook_id}\n"
        f"entries: {len(lorebook.entries)}\n"
        f"use: /rp lore use {lorebook_id[:8]}\n"
        f"inspect: /rp lore inspect {lorebook_id[:8]}"
    )


def lore_list(runtime: Any) -> str:
    """List imported lorebooks with a single-line source preview."""
    lorebooks = runtime.store.list_lorebooks()
    if not lorebooks:
        return "No Hermes Tavern lorebooks imported."
    lines = ["Hermes Tavern lorebooks:"]
    for lorebook in lorebooks:
        # 换行和连续空白压成单行，超过 48 个字符截断；空白来源显示为空。
        source = mobile_preview(lorebook.get("source") or "", 48)
        raw_name = str(lorebook["name"] or "")
        lines.append(
            "  {name} ({id}) source: {source}: {entry_count} entries, {enabled_count} enabled".format(
                name=mobile_preview(raw_name, len(raw_name)) or "untitled",
                id=lorebook["id"],
                source=source,
                entry_count=lorebook.get("entry_count") or 0,
                enabled_count=lorebook.get("enabled_count") or 0,
            )
        )
    return "\n".join(lines)


def lore_inspect(runtime: Any, command: RPCommand) -> str:
    if len(command.args) < 2:
        return "Usage: /rp lore inspect <lorebook> [limit] [page]"
    full_ref = " ".join(command.args[1:]).strip()
    parsed = _parse_ref_limit_page(command.args[1:], default_limit=5, max_limit=20)
    if parsed is None:
        return "Usage: /rp lore inspect <lorebook> [limit] [page]"
    lore_ref, limit, page = parsed
    if not lore_ref:
        return "Usage: /rp lore inspect <lorebook> [limit] [page]"
    lorebook = runtime.store.get_lorebook(lore_ref)
    if lorebook is None and lore_ref != full_ref:
        exact_lorebook = runtime.store.get_lorebook(full_ref)
        if exact_lorebook is not None and exact_lorebook["name"] == full_ref:
            lorebook = exact_lorebook
            limit = 5
            page = 1
    if lorebook is None:
        return _lorebook_not_found(lore_ref)
    entries = runtime.store.list_lorebook_entries(lorebook["id"])
    enabled_count = sum(1 for e in entries if _as_status_bool(e.get("enabled")))
    constant_count = sum(1 for e in entries if _as_status_bool(e.get("constant")))
    regex_count = sum(1 for e in entries if _as_status_bool(e.get("regex")))
    total = len(entries)
    total_pages = max(1, math.ceil(total / limit))
    page = min(page, total_pages)
    offset = (page - 1) * limit
    page_entries = entries[offset : offset + limit]
    raw_name = str(lorebook["name"] or "")
    name = mobile_preview(raw_name, len(raw_name)) or "untitled"
    raw_source = lorebook.get("source", "imported")
    source_text = "" if raw_source is None else str(raw_source)
    source = mobile_preview(source_text, len(source_text))
    lines = [
        f"Lorebook: {name} ({lorebook['id'][:8]})",
        f"source: {source}",
        f"entries: {total} total, {enabled_count} enabled, {constant_count} constant, {regex_count} regex",
        f"showing entries {offset + 1 if total else 0}-{offset + len(page_entries)} of {total} (page {page}/{total_pages})",
    ]
    for entry in page_entries:
        keys = _safe_lore_keys(entry.get("keys_json"))
        secondary, secondary_nesting_invalid = _debug_stored_lore_keys(
            entry.get("secondary_keys_json")
        )
        key_text = ", ".join(mobile_preview(k, len(k)) for k in keys[:3]) or "none"
        if len(keys) > 3:
            key_text += f", ... (+{len(keys) - 3})"
        flags = []
        if _as_status_bool(entry.get("enabled")):
            flags.append("enabled")
        else:
            flags.append("disabled")
        if _as_status_bool(entry.get("constant")):
            flags.append("constant")
        if _as_status_bool(entry.get("regex")):
            flags.append("regex")
        secondary_preview_suffix = ""
        selective_off = stored_flag_is_false(entry.get("raw_json"), "selective")
        if secondary:
            flags.append(f"secondary={len(secondary)}")
            if selective_off:
                flags.append("secondary-filter=off")
            else:
                flags.append(f"selective-logic={_selective_logic_label(entry.get('raw_json'))}")
            secondary_text = ", ".join(mobile_preview(key, len(key)) for key in secondary[:3])
            if len(secondary) > 3:
                secondary_text += f", ... (+{len(secondary) - 3})"
            secondary_preview_suffix = f" secondary-keys=[{secondary_text}]"
        elif secondary_nesting_invalid:
            if selective_off:
                flags.append("secondary-filter=off")
            else:
                flags.append(f"selective-logic={_selective_logic_label(entry.get('raw_json'))}")
                flags.append("invalid key nesting")
        content = entry.get("content")
        preview = mobile_preview(content if isinstance(content, str) else "", 72)
        order = _display_insertion_order(entry.get("insertion_order"))
        raw_position = display_lore_position(entry.get("position"))
        position = mobile_preview(raw_position, len(raw_position)) or "before_char"
        raw_title = str(entry.get("title") or "")
        title = mobile_preview(raw_title, len(raw_title)) or "untitled"
        lines.append(
            f"  - {title} [{', '.join(flags)}]: keys=[{key_text}]{secondary_preview_suffix} — {preview} | position={position} | order={order}"
        )
    if page > 1:
        lines.append(f"prev: /rp lore inspect {lorebook['id'][:8]} {limit} {page - 1}")
    if page < total_pages:
        lines.append(f"next: /rp lore inspect {lorebook['id'][:8]} {limit} {page + 1}")
    lines.append(f"use: /rp lore use {lorebook['id'][:8]}")
    lines.append("test: /rp lore test <message>")
    return "\n".join(lines)


def lore_use(runtime: Any, command: RPCommand, event: Any) -> str:
    if len(command.args) < 2:
        return "Usage: /rp lore use <lorebook>"
    lore_ref = " ".join(command.args[1:]).strip()
    lorebook = runtime.store.get_lorebook(lore_ref)
    if lorebook is None:
        return _lorebook_not_found(lore_ref)
    session_key = session_key_from_event(event)
    if runtime.store.get_active_session(session_key) is None:
        return "No active Hermes Tavern session. Start one with /rp start <card>."
    runtime.store.set_session_lorebook(session_key, lorebook["id"])
    entries = runtime.store.list_lorebook_entries(lorebook["id"])
    enabled = sum(1 for entry in entries if _as_status_bool(entry.get("enabled")))
    raw_name = str(lorebook["name"] or "")
    name = mobile_preview(raw_name, len(raw_name)) or "untitled"
    return f"Hermes Tavern lorebook bound: {name} ({lorebook['id']})\nenabled entries: {enabled}"


def lore_clear(runtime: Any, event: Any) -> str:
    session_key = session_key_from_event(event)
    if runtime.store.get_active_session(session_key) is None:
        return "No active Hermes Tavern session."
    runtime.store.set_session_lorebook(session_key, None)
    return "Hermes Tavern lorebook cleared for this session."


def lore_set_entry_enabled(runtime: Any, command: RPCommand, event: Any, *, enabled: bool) -> str:
    session = runtime.store.get_active_session(session_key_from_event(event))
    if session is None or not session.get("lorebook_id"):
        return "No active lorebook bound. Start a session and run /rp lore use <lorebook>."
    if len(command.args) < 2:
        action = "enable" if enabled else "disable"
        return f"Usage: /rp lore {action} <entry>"
    entry_ref = " ".join(command.args[1:]).strip()
    entry = runtime.store.get_lorebook_entry(entry_ref, lorebook_id=session["lorebook_id"])
    if entry is None:
        return f"Lorebook entry not found in active lorebook: {entry_ref}"
    runtime.store.set_lorebook_entry_enabled(entry["id"], enabled)
    raw_title = str(entry.get("title") or "")
    title = mobile_preview(raw_title, len(raw_title)) or "untitled"
    return f"Hermes Tavern lore entry {'enabled' if enabled else 'disabled'}: {title}"


def lore_test(runtime: Any, command: RPCommand, event: Any) -> str:
    session = runtime.store.get_active_session(session_key_from_event(event))
    if session is None or not session.get("lorebook_id"):
        return "No active lorebook bound. Start a session and run /rp lore use <lorebook>."
    message = " ".join(command.args[1:]).strip()
    if not message:
        return "Usage: /rp lore test <message>"
    entries = runtime.store.list_lorebook_entries(session["lorebook_id"])
    entries_by_id = {str(entry.get("id") or ""): entry for entry in entries}
    result = match_lorebook_entries(entries, message)
    lines = [
        f"Lorebook test: {len(result.matches)} matched, {len(result.excluded)} excluded, tokens: {result.token_budget}",
    ]
    if result.matches:
        lines.append("matched:")
        for match in result.matches[:8]:
            title = mobile_preview(match.title, len(match.title)) or "untitled"
            raw_reason = "" if match.reason is None else str(match.reason)
            reason = mobile_preview(raw_reason, len(raw_reason))
            raw_position = display_lore_position(match.position)
            position = mobile_preview(raw_position, len(raw_position)) or "before_char"
            suffix = _secondary_filter_test_suffix(
                entries_by_id.get(match.entry_id), reason, match.secondary_filter_reached,
            )
            lines.append(f"  + {title}: {reason}{suffix} | position={position}")
        if len(result.matches) > 8:
            lines.append(f"  ... {len(result.matches) - 8} more matched")
    else:
        lines.append("matched: none")
    if result.excluded:
        lines.append("excluded sample:")
        for match in result.excluded[:8]:
            title = mobile_preview(match.title, len(match.title)) or "untitled"
            raw_reason = "" if match.reason is None else str(match.reason)
            reason = mobile_preview(raw_reason, len(raw_reason))
            raw_position = display_lore_position(match.position)
            position = mobile_preview(raw_position, len(raw_position)) or "before_char"
            suffix = _secondary_filter_test_suffix(
                entries_by_id.get(match.entry_id), reason, match.secondary_filter_reached,
            )
            lines.append(f"  - {title}: {reason}{suffix} | position={position}")
        if len(result.excluded) > 8:
            lines.append(f"  ... {len(result.excluded) - 8} more excluded")
    lines.append("debug: /rp lore debug")
    return "\n".join(lines)


def _debug_stored_lore_keys(value: Any) -> tuple[list[str], bool]:
    """一次受保护解码，返回调试预览键和无效嵌套状态。

    JSON ``ValueError``（含超限整数）回退为空键，与 ``_safe_lore_keys`` 一致。
    ``RecursionError`` 与嵌套容器保留匹配器的无效嵌套结果。
    预览键最多展开两层遗留 JSON 字符串包装。
    """
    preview_limit = 2  # 与 _safe_lore_keys 的检查解码次数一致。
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


def _lore_debug_regex_rejection(
    keys: list[str],
    secondary: list[str],
    *,
    enabled: bool,
    constant: bool,
    regex: bool,
    selective_off: bool,
) -> str | None:
    """Return the first bounded regex rejection reason without compiling user keys."""
    if not enabled or constant or not regex or not keys:
        return None
    for key in keys:
        reason = regex_key_rejection_reason(key)
        if reason is not None:
            return reason
    if secondary and not selective_off:
        for key in secondary:
            reason = regex_key_rejection_reason(key)
            if reason is not None:
                return reason
    return None


def lore_debug(runtime: Any, event: Any) -> str:
    session = runtime.store.get_active_session(session_key_from_event(event))
    if session is None:
        return "No active Hermes Tavern session."
    lorebook_id = session.get("lorebook_id")
    if not lorebook_id:
        return "No lorebook bound to this session."
    lorebook = runtime.store.get_lorebook(lorebook_id)
    entries = runtime.store.list_lorebook_entries(lorebook_id)
    if lorebook is None:
        display_name = lorebook_id
    else:
        raw_name = str(lorebook.get('name') or '')
        display_name = mobile_preview(raw_name, len(raw_name)) or 'untitled'
    lines = [f"Lorebook: {display_name} ({lorebook_id})", f"entries: {len(entries)}"]
    for entry in entries:
        keys = _safe_lore_keys(entry.get("keys_json"))
        # 预览键和嵌套状态来自同一次解码，超限整数不再中断后续条目。
        secondary, secondary_nesting_invalid = _debug_stored_lore_keys(
            entry.get("secondary_keys_json")
        )
        is_enabled = _as_status_bool(entry.get("enabled"))
        state = "enabled" if is_enabled else "disabled"
        order = _display_insertion_order(entry.get("insertion_order"))
        raw_position = display_lore_position(entry.get("position"))
        display = mobile_preview(raw_position, len(raw_position)) or "before_char"
        is_constant = _as_status_bool(entry.get("constant"))
        is_regex = _as_status_bool(entry.get("regex"))
        selective_off = False
        flags = []
        if is_constant:
            flags.append("constant")
        if is_regex:
            flags.append("regex")
        flag_text = f" [{', '.join(flags)}]" if flags else ""
        raw_title = str(entry.get("title") or "")
        title = mobile_preview(raw_title, len(raw_title)) or "untitled"
        displayed_keys = _preview_lore_keys(keys)
        line = f"  - {title}: {state}{flag_text}, keys={displayed_keys}"
        if len(keys) > 3:
            line += f", ... (+{len(keys) - 3} keys)"
        if secondary:
            selective_off = stored_flag_is_false(entry.get("raw_json"), "selective")
            line += f", secondary={len(secondary)}"
            if selective_off:
                line += ", secondary-filter=off"
            else:
                line += f", selective-logic={_selective_logic_label(entry.get('raw_json'))}"
            displayed_secondary = _preview_lore_keys(secondary)
            line += f", secondary-keys={displayed_secondary}"
            if len(secondary) > 3:
                line += f", ... (+{len(secondary) - 3} secondary keys)"
        elif secondary_nesting_invalid:
            # 折叠后的空列表仍要读取 selective，关闭的过滤器不按激活嵌套处理。
            selective_off = stored_flag_is_false(entry.get("raw_json"), "selective")
            if selective_off:
                line += ", secondary-filter=off"
            else:
                line += f", selective-logic={_selective_logic_label(entry.get('raw_json'))}"
        line += f", order={order}, position={display}"
        # 空正文或有效概率<=0 时与匹配器一致，在扫描激活键之前短路。
        content = str(entry.get("content") or "")
        if not content.strip() or effective_lore_probability(entry) <= 0:
            rejection = None
        elif (
            secondary_nesting_invalid
            and not selective_off
            and is_enabled
            and not is_constant
        ):
            # 激活的无效次级过滤先于主键诊断拒绝，且不扫描键。
            rejection = "invalid key nesting"
        else:
            rejection = _lore_debug_regex_rejection(
                keys,
                secondary,
                enabled=is_enabled,
                constant=is_constant,
                regex=is_regex,
                selective_off=selective_off,
            )
        if rejection is not None:
            line += f", {rejection}"
        lines.append(line)
    return "\n".join(lines)
