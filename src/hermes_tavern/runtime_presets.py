"""Preset commands for Hermes Tavern runtime."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from hermes_tavern.commands import RPCommand
from hermes_tavern.hermes_home import get_hermes_home
from hermes_tavern.identity import session_key_from_event
from hermes_tavern.import_policy import resolve_import_path
from hermes_tavern.importers.presets import coerce_legacy_enabled, import_preset_file
from hermes_tavern.runtime_utils import (
    mobile_preview,
    module_risk_details,
    module_risk_counts,
    module_risk_counts_db,
    usable_module_counts,
)

_IMPORTABLE_PRESET_SUFFIXES = {".json", ".txt"}


def _preset_not_found(ref: str) -> str:
    if ref.strip().lower() == "last":
        return "No preset has been imported yet. Import a preset first: /rp preset import <file>"
    return f"Preset not found: {ref}"


def _coerce_raw_json_object(value: Any) -> dict[str, Any] | None:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError, json.JSONDecodeError):
            return None
        return parsed if isinstance(parsed, dict) else None
    return None


def _preset_export_filename(preset_id: Any) -> str:
    safe = "".join(
        char if char.isalnum() or char in {"-", "_", "."} else "_"
        for char in str(preset_id)
    ).strip("._-")
    return f"preset_{safe or 'unknown'}.json"


def _coerce_export_bool(value: Any) -> bool:
    return coerce_legacy_enabled(value) is True


def _coerce_prompt_module_payload(module: dict[str, Any]) -> dict[str, Any]:
    prompt = {
        "name": module.get("name", ""),
        "role": module.get("role", ""),
        "content": module.get("content", ""),
        "enabled": _coerce_export_bool(module.get("enabled", 0)),
        "position": module.get("position", ""),
        "insertion_order": module.get("insertion_order", 0),
    }
    raw = _coerce_raw_json_object(module.get("raw_json"))
    if raw is not None:
        prompt["raw"] = raw
    return prompt


def _normalize_preset_payload(preset: dict[str, Any], modules: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "name": preset.get("name", ""),
        "source": preset.get("source", ""),
        "prompts": [_coerce_prompt_module_payload(module) for module in modules],
    }


def _build_preset_export_path(preset_id: Any) -> Path:
    export_dir = get_hermes_home() / "plugins" / "hermes-tavern" / "exports" / "presets"
    export_dir.mkdir(parents=True, exist_ok=True)
    export_path = export_dir / _preset_export_filename(preset_id)
    export_dir_resolved = export_dir.resolve()
    if not export_path.resolve().is_relative_to(export_dir_resolved):
        export_path = export_dir / _preset_export_filename("unknown")
    return export_path


def preset_command(runtime: Any, command: RPCommand, event: Any) -> str:
    subcommand = command.args[0].lower() if command.args else "list"
    if subcommand == "import":
        return runtime._preset_import(command, event)
    if subcommand == "list":
        return runtime._preset_list()
    if subcommand == "inspect":
        return runtime._preset_inspect(command)
    if subcommand == "use":
        return runtime._preset_use(command, event)
    if subcommand == "export":
        return preset_export(runtime, command)
    if subcommand == "clear":
        return preset_clear(runtime, event)
    return "Usage: /rp preset import <file> | /rp preset list | /rp preset inspect <preset> | /rp preset use <preset> | /rp preset export <preset> | /rp preset clear"


def preset_import(runtime: Any, command: RPCommand, event: Any) -> str:
    explicit_value = " ".join(command.args[1:]) if len(command.args) >= 2 else None
    decision = resolve_import_path(
        event,
        explicit_value,
        label="preset",
        suffixes=_IMPORTABLE_PRESET_SUFFIXES,
        usage="Usage: /rp preset import <file.json|file.txt>",
        attach_tip="a .json or .txt ST preset",
    )
    if decision.error:
        return decision.error
    path = decision.value
    assert path is not None
    try:
        preset = import_preset_file(path)
    except (FileNotFoundError, NotADirectoryError):
        return f"Preset file not found: {path}"
    except UnicodeDecodeError:
        return "Preset import failed: save the file as UTF-8 and try again."
    except OSError:
        return "Preset import failed: unable to read the file."
    preset_id = runtime.store.save_preset(preset)
    runtime.store.set_last_preset(preset_id)
    counts = module_risk_counts(preset.modules)
    # 回执只折叠展示名；空白名回退到完整 id。存储保持原名，后续命令仍用完整 id。
    display_name = mobile_preview(preset.name, len(preset.name)) or preset_id
    lines = [
        f"Imported ST preset: {display_name}",
        f"id: {preset_id}",
        "modules:",
    ]
    for key in ("safe", "adult_fiction", "jailbreak", "disallowed"):
        if counts.get(key, 0):
            suffix = " disabled" if key in {"jailbreak", "disallowed"} else ""
            lines.append(f"  {key}: {counts[key]}{suffix}")
    lines.append("Jailbreak/disallowed modules are preserved as disabled imported assets and are not active system prompts.")
    lines.append(f"use: /rp preset use {preset_id}")
    lines.append(f"inspect: /rp preset inspect {preset_id}")
    return "\n".join(lines)


def preset_list(runtime: Any) -> str:
    presets = runtime.store.list_presets()
    if not presets:
        return "No Hermes Tavern presets imported."
    lines = ["Hermes Tavern presets:"]
    for preset in presets:
        # 插值前压缩名称与来源：名称折叠为空白单行并保留全长（空白名回退 id），来源截断至 48 字符。
        raw_name = preset["name"]
        display_name = mobile_preview(raw_name, len(raw_name)) or preset["id"]
        source = mobile_preview(preset.get("source") or "", 48)
        lines.append(
            "  {name} ({id}) source: {source}: {module_count} modules, {enabled_count} enabled".format(
                name=display_name,
                id=preset["id"],
                source=source,
                module_count=preset.get("module_count") or 0,
                enabled_count=preset.get("enabled_count") or 0,
            )
        )
    return "\n".join(lines)


def preset_inspect(runtime: Any, command: RPCommand) -> str:
    if len(command.args) < 2:
        return "Usage: /rp preset inspect <preset>"
    preset_ref = " ".join(command.args[1:]).strip()
    preset = runtime.store.get_preset(preset_ref)
    if preset is None:
        return _preset_not_found(preset_ref)
    # 仅复制行供汇总和预览；enabled 按历史值规范，不回写存储。
    modules = [
        {**row, "enabled": _coerce_export_bool(row.get("enabled"))}
        for row in runtime.store.list_prompt_modules(preset["id"])
    ]
    counts = module_risk_counts_db(modules)
    raw_name = preset.get("name") or ""
    folded = mobile_preview(raw_name, len(raw_name))
    display_name = folded or preset["id"]
    # 仅当原始名称非空、未被折叠改写且按现有查找规则仍指向当前预设时才在绑定提示中复用原名。
    resolved = runtime.store.get_preset(raw_name) if raw_name and folded == raw_name else None
    hint_ref = (
        raw_name
        if resolved is not None and resolved["id"] == preset["id"]
        else preset["id"]
    )
    lines = [
        f"Preset: {display_name} ({preset['id'][:8]})",
        # 仅压缩 inspect 输出：换行压成单行，超过 96 截断，空或缺失来源显示为空。
        f"source: {mobile_preview(preset.get('source') or '', 96)}",
        f"modules: {len(modules)} total",
        f"  safe: {counts['safe']} enabled, adult_fiction: {counts['adult_fiction']} enabled, risky: {counts['risky_disabled']} disabled",
        "module previews:",
    ]
    for module in modules[:5]:
        risk, _ = module_risk_details(module)
        status = "enabled" if module["enabled"] else "disabled"
        preview = mobile_preview(module["content"], 60)
        # Display folds internal whitespace. The stored position is not rewritten.
        position = mobile_preview(str(module.get("position") or ""), 10**6) or "before_char"
        raw_module_name = str(module.get("name") or "")
        module_name = mobile_preview(raw_module_name, len(raw_module_name)) or "untitled"
        lines.append(f"  - {module_name}: {risk} ({status}) — {preview} | position={position}")
    hidden_modules = len(modules) - 5
    if hidden_modules > 0:
        lines.append(f"more modules: +{hidden_modules}")
    lines.append(f"use: /rp preset use {hint_ref}")
    return "\n".join(lines)


def preset_use(runtime: Any, command: RPCommand, event: Any) -> str:
    if len(command.args) < 2:
        return "Usage: /rp preset use <preset>"
    preset_ref = " ".join(command.args[1:]).strip()
    preset = runtime.store.get_preset(preset_ref)
    if preset is None:
        return _preset_not_found(preset_ref)
    session_key = session_key_from_event(event)
    session = runtime.store.get_active_session(session_key)
    if session is None:
        return "No active Hermes Tavern session. Start one with /rp start <card>."
    if not runtime.store.set_session_preset(session_key, preset["id"]):
        return "Could not bind preset to active session."
    modules = runtime.store.list_prompt_modules(preset["id"])
    usable = usable_module_counts(modules, session.get("content_mode") or "safe")
    # 绑定回执只折叠展示名；空白名回退完整 id，存储原名不变。
    raw_name = preset.get("name") or ""
    display_name = mobile_preview(raw_name, len(raw_name)) or preset["id"]
    return (
        f"Hermes Tavern preset bound: {display_name} ({preset['id']})\n"
        f"active safe modules: {usable.get('safe', 0)}\n"
        f"active adult-fiction modules: {usable.get('adult_fiction', 0)}\n"
        f"disabled risky modules: {usable.get('disabled_risky', 0)}"
    )


def preset_clear(runtime: Any, event: Any) -> str:
    session_key = session_key_from_event(event)
    if runtime.store.get_active_session(session_key) is None:
        return "No active Hermes Tavern session."
    runtime.store.set_session_preset(session_key, None)
    return "Hermes Tavern preset cleared for this session."


def preset_export(runtime: Any, command: RPCommand) -> str:
    if len(command.args) < 2:
        return "Usage: /rp preset export <preset>"

    preset_ref = " ".join(command.args[1:]).strip()
    if not preset_ref:
        return "Usage: /rp preset export <preset>"

    preset = runtime.store.get_preset(preset_ref)
    if preset is None:
        return _preset_not_found(preset_ref)

    payload = _coerce_raw_json_object(preset.get("raw_json"))
    if payload is None:
        modules = runtime.store.list_prompt_modules(preset["id"])
        payload = _normalize_preset_payload(preset, modules)

    export_path = _build_preset_export_path(preset["id"])
    export_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return f'Preset exported as JSON.\nfile: {export_path}\nMEDIA:"{export_path}"'
