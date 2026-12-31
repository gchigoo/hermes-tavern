import json
import random
import sys
from copy import deepcopy
from pathlib import Path

import pytest

from plugins.hermes_tavern.commands import RPCommand
from plugins.hermes_tavern.db import TavernStore
from plugins.hermes_tavern.importers.cards import parse_character_card
from plugins.hermes_tavern.importers.lorebooks import (
    ImportedLorebook,
    ImportedLorebookEntry,
    import_st_lorebook_json,
)
from plugins.hermes_tavern import runtime_lore
from plugins.hermes_tavern.lorebook import LoreMatch, LoreMatchResult, match_lorebook_entries
from plugins.hermes_tavern.runtime import TavernRuntime
from plugins.hermes_tavern.runtime_utils import mobile_preview
from plugins.hermes_tavern.hermes_home import get_hermes_home


class Source:
    platform = "telegram"
    chat_id = "chat-1"
    thread_id = None
    user_id = "user-1"


class Event:
    source = Source()
    text = ""


def _extract_export_path(response: str) -> Path:
    line = next(line for line in response.splitlines() if line.startswith("file: "))
    return Path(line.split("file: ", 1)[1])


def _parse_session_from_runtime(runtime: TavernRuntime, session_key: str) -> dict:
    session = runtime.store.get_active_session(session_key)
    assert session is not None
    return deepcopy(session)


def _canonical_json(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


@pytest.mark.asyncio
@pytest.mark.parametrize("matched_count", [8, 10])
async def test_lore_runtime_test_reports_truncated_matches(tmp_path, matched_count):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store.start_session(session_key)
    entries = tuple(
        ImportedLorebookEntry(
            id=f"moon-{index}", title=f"Moon {index}", content="Content", keys=("moon",),
        )
        for index in range(matched_count)
    )
    lorebook_id = store.save_lorebook(
        ImportedLorebook(name="Atlas", source="test", raw={"name": "Atlas"}, entries=entries, id="atlas")
    )
    store.set_session_lorebook(session_key, lorebook_id)

    response = await TavernRuntime(store).handle_command(RPCommand("lore", ["test", "moon"], "/rp lore test moon"), Event())

    lines = response.splitlines()
    assert lines[0].startswith(f"Lorebook test: {matched_count} matched, 0 excluded,")
    assert sum(line.startswith("  + Moon ") for line in lines) == 8
    assert all(" | position=before_char" in line for line in lines if line.startswith("  + "))
    if matched_count == 8:
        assert not any("more matched" in line for line in lines)
    else:
        assert lines[-2] == "  ... 2 more matched"


@pytest.mark.asyncio
async def test_lore_runtime_test_folds_match_titles(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store.start_session(session_key)
    entries = (
        ImportedLorebookEntry(
            id="trail", title="Pond\r\n  Trail", content="A path beside the pond.",
            keys=("pond",), position="after_char",
        ),
        ImportedLorebookEntry(
            id="hours", title="Greenhouse\tVisiting\u2028Hours", content="Open mornings.",
            keys=("greenhouse",), position="in_chat",
        ),
        ImportedLorebookEntry(
            id="blank", title=" \n\t ", content="A place to rest.", keys=("bench",),
        ),
        ImportedLorebookEntry(
            id="map", title="", content="A map at the entrance.", keys=("pond",),
        ),
    )
    lorebook_id = store.save_lorebook(
        ImportedLorebook(name="Garden Guide", source="test", raw={}, entries=entries, id="garden")
    )
    store.set_session_lorebook(session_key, lorebook_id)

    response = await TavernRuntime(store).handle_command(
        RPCommand("lore", ["test", "pond"], "/rp lore test pond"), Event()
    )

    lines = response.splitlines()
    assert lines[0].startswith("Lorebook test: 2 matched, 2 excluded,")
    assert "  + Pond Trail: key match: pond | position=after_char" in lines
    assert "  - Greenhouse Visiting Hours: no primary key match | position=in_chat" in lines
    assert "  - untitled: no primary key match | position=before_char" in lines
    assert f"  + {lorebook_id}:map: key match: pond | position=before_char" in lines
    assert {row["id"]: row["title"] for row in store.list_lorebook_entries(lorebook_id)} == {
        f"{lorebook_id}:{entry.id}": entry.title for entry in entries
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("name", "display_name"),
    [
        ("Archive\r\n\t" + "Garden " * 16 + "\u2028Atlas", "Archive " + "Garden " * 16 + "Atlas"),
        (" \n\t ", "untitled"),
    ],
)
@pytest.mark.parametrize(
    ("entry_title", "display_title"),
    [
        ("Moon", "Moon"),
        ("Pond\r\n\tTrail\u2028North", "Pond Trail North"),
        ("Moon " + "Orbit " * 22 + "Watch", "Moon " + "Orbit " * 22 + "Watch"),
        (" \n\t\u2028 ", "untitled"),
    ],
)
async def test_lore_debug_folds_lorebook_name(tmp_path, name, display_name, entry_title, display_title):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store.start_session(session_key)
    entry = ImportedLorebookEntry(id="moon", title=entry_title, content="Content", keys=("moon",))
    lorebook_id = store.save_lorebook(
        ImportedLorebook(name=name, source="test", raw={"name": name}, entries=(entry,), id="atlas")
    )
    store.set_session_lorebook(session_key, lorebook_id)
    runtime = TavernRuntime(store)

    response = await runtime.handle_command(RPCommand("lore", ["debug"], "/rp lore debug"), Event())

    lines = response.splitlines()
    assert len(lines) == 3
    header, count, detail = lines
    assert header == f"Lorebook: {display_name} ({lorebook_id})"
    assert count == "entries: 1"
    assert detail == f"  - {display_title}: enabled, keys=['moon'], order=0, position=before_char"
    assert store.get_lorebook(lorebook_id)["name"] == name
    assert store.get_active_session(session_key)["lorebook_id"] == lorebook_id
    stored_entries = store.list_lorebook_entries(lorebook_id)
    assert len(stored_entries) == 1
    assert stored_entries[0]["title"] == entry_title


@pytest.mark.asyncio
async def test_lore_runtime_inspect_and_debug_report_omitted_primary_keys(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store.start_session(session_key)
    entries = (
        ImportedLorebookEntry(
            id="long", title="Long", content="Content",
            keys=("moon", " ", "tide", "star", "sky", "orbit"),
            secondary_keys=("night",),
        ),
        ImportedLorebookEntry(
            id="boundary", title="Boundary", content="Content", keys=("one", "two", "three"),
        ),
        ImportedLorebookEntry(id="empty", title="Empty", content="Content", keys=(" ",)),
    )
    lorebook_id = store.save_lorebook(
        ImportedLorebook(name="Atlas", source="test", raw={"name": "Atlas"}, entries=entries, id="atlas")
    )
    store.set_session_lorebook(session_key, lorebook_id)
    runtime = TavernRuntime(store)
    event = Event()
    response = await runtime.handle_command(
        RPCommand("lore", ["inspect", lorebook_id], f"/rp lore inspect {lorebook_id}"), event
    )

    assert (
        "Long [enabled, secondary=1, selective-logic=any]: keys=[moon, tide, star, ... (+2)] "
        "secondary-keys=[night] — Content"
    ) in response
    assert "Boundary [enabled]: keys=[one, two, three] —" in response
    assert "Empty [enabled]: keys=[none] —" in response
    assert "sky" not in response and "orbit" not in response

    debug = await runtime.handle_command(RPCommand("lore", ["debug"], "/rp lore debug"), event)
    debug_lines = debug.splitlines()
    assert (
        "  - Long: enabled, keys=['moon', 'tide', 'star'], ... (+2 keys), secondary=1, selective-logic=any, secondary-keys=['night'], order=0, position=before_char"
    ) in debug_lines
    assert "  - Boundary: enabled, keys=['one', 'two', 'three'], order=0, position=before_char" in debug_lines
    assert "  - Empty: enabled, keys=[], order=0, position=before_char" in debug_lines


@pytest.mark.asyncio
async def test_lore_runtime_inspect_previews_multiline_activation_keys(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    primary = "moon\r\ntide"
    secondary = "night\twatch\u2028shift"
    entry = ImportedLorebookEntry(
        id="multiline", title="Multiline", content="Content",
        keys=(primary, "star", "orbit", "comet"),
        secondary_keys=(secondary, "sky", "cloud", "dawn"),
    )
    lorebook_id = store.save_lorebook(
        ImportedLorebook(name="Atlas", source="test", raw={}, entries=(entry,), id="atlas")
    )
    runtime = TavernRuntime(store)

    response = await runtime.handle_command(
        RPCommand("lore", ["inspect", lorebook_id], f"/rp lore inspect {lorebook_id}"), Event()
    )

    assert (
        "  - Multiline [enabled, secondary=4, selective-logic=any]: keys=[moon tide, star, orbit, ... (+1)] "
        "secondary-keys=[night watch shift, sky, cloud, ... (+1)] — Content | position=before_char | order=0"
    ) in response.splitlines()
    stored = store.list_lorebook_entries(lorebook_id)[0]
    assert json.loads(stored["keys_json"]) == list(entry.keys)
    assert json.loads(stored["secondary_keys_json"]) == list(entry.secondary_keys)


@pytest.mark.asyncio
async def test_lore_debug_folds_multiline_activation_keys(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store.start_session(session_key)
    primary = "moon\r\ntide"
    secondary = "night\twatch\u2028shift"
    entry = ImportedLorebookEntry(
        id="multiline", title="Multiline", content="Content",
        keys=(primary, "star", "orbit", "comet"),
        secondary_keys=(secondary, "sky", "cloud", "dawn"),
    )
    lorebook_id = store.save_lorebook(
        ImportedLorebook(name="Atlas", source="test", raw={}, entries=(entry,), id="atlas")
    )
    store.set_session_lorebook(session_key, lorebook_id)
    runtime = TavernRuntime(store)

    response = await runtime.handle_command(
        RPCommand("lore", ["debug"], "/rp lore debug"), Event()
    )

    assert (
        "  - Multiline: enabled, keys=['moon tide', 'star', 'orbit'], ... (+1 keys), "
        "secondary=4, selective-logic=any, secondary-keys=['night watch shift', 'sky', 'cloud'], "
        "... (+1 secondary keys), order=0, position=before_char"
    ) in response.splitlines()
    assert "comet" not in response and "dawn" not in response
    stored = store.list_lorebook_entries(lorebook_id)[0]
    assert json.loads(stored["keys_json"]) == list(entry.keys)
    assert json.loads(stored["secondary_keys_json"]) == list(entry.secondary_keys)


@pytest.mark.asyncio
async def test_lore_runtime_inspect_and_debug_distinguish_inactive_secondary_filters(tmp_path, monkeypatch):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store.start_session(session_key)
    entries = (
        ImportedLorebookEntry(
            id="off", title="Filter Off", content="Content", keys=("moon",),
            secondary_keys=("night", " ", "sky", "cloud", "dawn"), raw={"selective": False},
        ),
        ImportedLorebookEntry(
            id="default", title="Default Filter", content="Content", keys=("moon",),
            secondary_keys=("night", "sky", "cloud"),
        ),
        ImportedLorebookEntry(
            id="blank", title="Blank Filter", content="Content", keys=("moon",),
            secondary_keys=(" ",), raw={"selective": False},
        ),
    )
    lorebook_id = store.save_lorebook(
        ImportedLorebook(name="Atlas", source="test", raw={}, entries=entries, id="atlas")
    )
    store.set_session_lorebook(session_key, lorebook_id)
    runtime = TavernRuntime(store)
    event = Event()

    response = await runtime.handle_command(
        RPCommand("lore", ["inspect", lorebook_id], f"/rp lore inspect {lorebook_id}"), event,
    )

    assert (
        "Filter Off [enabled, secondary=4, secondary-filter=off]: "
        "keys=[moon] secondary-keys=[night, sky, cloud, ... (+1)] — Content"
    ) in response
    assert "Default Filter [enabled, secondary=3, selective-logic=any]: keys=[moon] secondary-keys=[night, sky, cloud] — Content" in response
    assert "Blank Filter [enabled]: keys=[moon] — Content" in response
    assert "dawn" not in response
    debug = await runtime.handle_command(RPCommand("lore", ["debug"], "/rp lore debug"), event)
    assert (
        "  - Filter Off: enabled, keys=['moon'], secondary=4, secondary-filter=off, "
        "secondary-keys=['night', 'sky', 'cloud'], ... (+1 secondary keys), order=0, position=before_char"
    ) in debug.splitlines()
    assert (
        "  - Default Filter: enabled, keys=['moon'], secondary=3, selective-logic=any, secondary-keys=['night', 'sky', 'cloud'], order=0, position=before_char"
    ) in debug.splitlines()
    assert "  - Blank Filter: enabled, keys=['moon'], order=0, position=before_char" in debug.splitlines()

    lazy_entries = (
        ImportedLorebookEntry(
            id="plain-empty", title="Plain Empty", content="Content", keys=("moon",),
            secondary_keys=(), raw={"selective": False, "row": "plain"},
        ),
        ImportedLorebookEntry(
            id="disabled-empty", title="Disabled Empty", content="Content", keys=("sun",),
            secondary_keys=(), enabled=False, raw={"selective": False, "row": "disabled"},
        ),
        ImportedLorebookEntry(
            id="constant-empty", title="Constant Empty", content="Content", keys=("star",),
            secondary_keys=(), constant=True, raw={"selective": False, "row": "constant"},
        ),
        ImportedLorebookEntry(
            id="blank-secondary", title="Blank Secondary", content="Content", keys=("mist",),
            secondary_keys=(" ",), raw={"selective": False, "row": "blank"},
        ),
        ImportedLorebookEntry(
            id="with-secondary", title="With Secondary", content="Content", keys=("dawn",),
            secondary_keys=("night",), raw={"selective": False, "row": "secondary"},
        ),
    )
    lazy_book_id = store.save_lorebook(
        ImportedLorebook(name="Lazy Atlas", source="test", raw={}, entries=lazy_entries, id="atlas-lazy")
    )
    store.set_session_lorebook(session_key, lazy_book_id)
    stored_lazy_entries = store.list_lorebook_entries(lazy_book_id)
    raw_payloads = {row["raw_json"]: row["title"] for row in stored_lazy_entries}
    decoded_entries: list[str] = []
    loads = json.loads

    def recording_loads(value, *args, **kwargs):
        if isinstance(value, str) and value in raw_payloads:
            decoded_entries.append(raw_payloads[value])
        return loads(value, *args, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(json, "loads", recording_loads)
        lazy_debug = await runtime.handle_command(RPCommand("lore", ["debug"], "/rp lore debug"), event)

    lazy_lines = lazy_debug.splitlines()
    assert decoded_entries == ["With Secondary"]
    assert "  - Plain Empty: enabled, keys=['moon'], order=0, position=before_char" in lazy_lines
    assert "  - Disabled Empty: disabled, keys=['sun'], order=0, position=before_char" in lazy_lines
    assert "  - Constant Empty: enabled [constant], keys=['star'], order=0, position=before_char" in lazy_lines
    assert "  - Blank Secondary: enabled, keys=['mist'], order=0, position=before_char" in lazy_lines
    assert (
        "  - With Secondary: enabled, keys=['dawn'], secondary=1, secondary-filter=off, "
        "secondary-keys=['night'], order=0, position=before_char"
    ) in lazy_lines


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("stored_order", "expected"),
    [(7, "order=7"), (-3, "order=-3"), ("bad", "order=0")],
)
async def test_lore_runtime_reports_entry_insertion_order(tmp_path, stored_order, expected):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store.start_session(session_key)
    lorebook_id = store.save_lorebook(
        ImportedLorebook(
            name="Atlas",
            source="test",
            raw={"name": "Atlas"},
            entries=(
                ImportedLorebookEntry(
                    id="moon",
                    title="Moon",
                    content="Content",
                    keys=("moon",),
                    insertion_order=0 if not isinstance(stored_order, int) else stored_order,
                ),
            ),
            id="atlas",
        )
    )
    if not isinstance(stored_order, int):
        with store.connect() as conn:
            conn.execute(
                "UPDATE lorebook_entries SET insertion_order = ? WHERE lorebook_id = ?",
                (stored_order, lorebook_id),
            )
    store.set_session_lorebook(session_key, lorebook_id)
    runtime = TavernRuntime(store)
    event = Event()

    response = await runtime.handle_command(
        RPCommand("lore", ["inspect", lorebook_id], f"/rp lore inspect {lorebook_id}"),
        event,
    )
    debug = await runtime.handle_command(RPCommand("lore", ["debug"], "/rp lore debug"), event)

    assert f"Moon [enabled]: keys=[moon] — Content | position=before_char | {expected}" in response
    assert f"  - Moon: enabled, keys=['moon'], {expected}, position=before_char" in debug.splitlines()
    assert "Content" not in debug


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("stored_position", "expected"),
    [
        ("after_char", "position=after_char"),
        ("  in_chat  ", "position=in_chat"),
        ("", "position=before_char"),
        ("   ", "position=before_char"),
        ("7", "position=7"),
    ],
)
async def test_lore_runtime_inspect_and_debug_report_entry_position(tmp_path, stored_position, expected):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store.start_session(session_key)
    lorebook_id = store.save_lorebook(
        ImportedLorebook(
            name="Atlas",
            source="test",
            raw={"name": "Atlas"},
            entries=(
                ImportedLorebookEntry(
                    id="moon",
                    title="Moon",
                    content="Content",
                    keys=("moon",),
                    position=stored_position,
                ),
            ),
            id="atlas",
        )
    )
    runtime = TavernRuntime(store)
    response = await runtime.handle_command(
        RPCommand("lore", ["inspect", lorebook_id], f"/rp lore inspect {lorebook_id}"),
        Event(),
    )

    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store.start_session(session_key)
    store.set_session_lorebook(session_key, lorebook_id)
    stored_before = store.list_lorebook_entries(lorebook_id)
    assert stored_before[0]["position"] == stored_position
    debug = await runtime.handle_command(RPCommand("lore", ["debug"], "/rp lore debug"), Event())

    assert f"Moon [enabled]: keys=[moon] — Content | {expected} | order=0" in response
    assert f"  - Moon: enabled, keys=['moon'], order=0, {expected}" in debug.splitlines()
    assert store.list_lorebook_entries(lorebook_id) == stored_before


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("stored_position", "expected_position"),
    [
        pytest.param("in_chat\r\n\tsecondary", "in_chat secondary", id="crlf-tab"),
        pytest.param(
            "  in_chat\r\n\t  \u2028  secondary   slot  ",
            "in_chat secondary slot",
            id="unicode-line-separator-and-spaces",
        ),
        pytest.param(
            "after_char\r\n\t" + ("segment " * 20) + "\u2028end",
            "after_char " + ("segment " * 20) + "end",
            id="long-multiline-untruncated",
        ),
        pytest.param("", "before_char", id="empty"),
        pytest.param(" \r\n\t\u2028 ", "before_char", id="whitespace-only"),
        pytest.param("7", "7", id="numeric-string"),
        pytest.param(None, "before_char", id="legacy-none"),
        pytest.param(7, "before_char", id="legacy-int"),
    ],
)
async def test_lore_inspect_folds_entry_position(tmp_path, monkeypatch, stored_position, expected_position):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    lorebook_id = "atlas-pos-0123456789abcdef"
    initial_position = stored_position if isinstance(stored_position, str) else "after_char"
    store.save_lorebook(
        ImportedLorebook(
            name="Atlas",
            source="atlas.json",
            raw={"name": "Atlas"},
            entries=(
                ImportedLorebookEntry(
                    id="moon",
                    title="Moon",
                    content="Content",
                    keys=("moon",),
                    position=initial_position,
                ),
            ),
            id=lorebook_id,
        )
    )
    original_list_entries = store.list_lorebook_entries
    stored_before = original_list_entries(lorebook_id)
    assert stored_before[0]["position"] == initial_position

    if not isinstance(stored_position, str):
        def list_with_legacy_position(book_id: str):
            rows = [dict(row) for row in original_list_entries(book_id)]
            for row in rows:
                row["position"] = stored_position
            return rows

        monkeypatch.setattr(store, "list_lorebook_entries", list_with_legacy_position)

    response = await TavernRuntime(store).handle_command(
        RPCommand("lore", ["inspect", lorebook_id], f"/rp lore inspect {lorebook_id}"),
        Event(),
    )

    short_id = lorebook_id[:8]
    assert response.splitlines() == [
        f"Lorebook: Atlas ({short_id})",
        "source: atlas.json",
        "entries: 1 total, 1 enabled, 0 constant, 0 regex",
        "showing entries 1-1 of 1 (page 1/1)",
        f"  - Moon [enabled]: keys=[moon] — Content | position={expected_position} | order=0",
        f"use: /rp lore use {short_id}",
        "test: /rp lore test <message>",
    ]
    assert original_list_entries(lorebook_id) == stored_before


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("stored_position", "expected_position"),
    [
        pytest.param("in_chat\r\n\tsecondary", "in_chat secondary", id="crlf-tab"),
        pytest.param(
            "  in_chat\r\n\t  \u2028  secondary   slot  ",
            "in_chat secondary slot",
            id="unicode-line-separator-and-spaces",
        ),
        pytest.param("\u2028", "before_char", id="unicode-line-separator-only"),
        pytest.param(
            "after_char\r\n\t" + ("segment " * 20) + "\u2028end",
            "after_char " + ("segment " * 20) + "end",
            id="long-multiline-untruncated",
        ),
        pytest.param("", "before_char", id="empty"),
        pytest.param(" \r\n\t\u2028 ", "before_char", id="whitespace-only"),
        pytest.param("7", "7", id="numeric-string"),
        pytest.param(None, "before_char", id="legacy-none"),
        pytest.param(7, "before_char", id="legacy-int"),
    ],
)
async def test_lore_debug_folds_entry_position(tmp_path, monkeypatch, stored_position, expected_position):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store.start_session(session_key)
    lorebook_id = "atlas-debug-pos-0123456789abcdef"
    initial_position = stored_position if isinstance(stored_position, str) else "after_char"
    store.save_lorebook(
        ImportedLorebook(
            name="Atlas",
            source="atlas.json",
            raw={"name": "Atlas"},
            entries=(
                ImportedLorebookEntry(
                    id="moon",
                    title="Moon",
                    content="Content",
                    keys=("moon",),
                    position=initial_position,
                ),
            ),
            id=lorebook_id,
        )
    )
    store.set_session_lorebook(session_key, lorebook_id)
    original_list_entries = store.list_lorebook_entries
    stored_before = original_list_entries(lorebook_id)
    assert stored_before[0]["position"] == initial_position

    if not isinstance(stored_position, str):
        def list_with_legacy_position(book_id: str):
            rows = [dict(row) for row in original_list_entries(book_id)]
            for row in rows:
                row["position"] = stored_position
            return rows

        monkeypatch.setattr(store, "list_lorebook_entries", list_with_legacy_position)

    debug = await TavernRuntime(store).handle_command(
        RPCommand("lore", ["debug"], "/rp lore debug"),
        Event(),
    )

    assert debug.splitlines() == [
        f"Lorebook: Atlas ({lorebook_id})",
        "entries: 1",
        f"  - Moon: enabled, keys=['moon'], order=0, position={expected_position}",
    ]
    assert original_list_entries(lorebook_id) == stored_before


@pytest.mark.asyncio
async def test_lore_runtime_test_reports_match_and_excluded_positions(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store.start_session(session_key)
    lorebook_id = store.save_lorebook(
        ImportedLorebook(
            name="Atlas",
            source="test",
            raw={"name": "Atlas"},
            entries=(
                ImportedLorebookEntry(
                    id="after", title="After", content="After content", keys=("moon",), position="after_char",
                ),
                ImportedLorebookEntry(
                    id="chat", title="Chat", content="Chat content", keys=("moon",), position="  in_chat  ",
                ),
                ImportedLorebookEntry(
                    id="blank", title="Blank", content="Blank content", keys=("moon",), position="",
                ),
                ImportedLorebookEntry(
                    id="spaces", title="Spaces", content="Spaces content", keys=("tide",), position="   ",
                ),
                ImportedLorebookEntry(
                    id="off", title="Off", content="Off content", keys=("moon",), enabled=False, position="after_history",
                ),
            ),
            id="atlas",
        )
    )
    before = store.list_lorebook_entries(lorebook_id)
    runtime = TavernRuntime(store)
    await runtime.handle_command(RPCommand("lore", ["use", lorebook_id], f"/rp lore use {lorebook_id}"), Event())
    tested = await runtime.handle_command(RPCommand("lore", ["test", "moon"], "/rp lore test moon"), Event())
    lines = tested.splitlines()
    assert "  + After: key match: moon | position=after_char" in lines
    assert "  + Chat: key match: moon | position=in_chat" in lines
    assert "  + Blank: key match: moon | position=before_char" in lines
    assert "  - Spaces: no primary key match | position=before_char" in lines
    assert "  - Off: disabled | position=after_history" in lines
    assert store.list_lorebook_entries(lorebook_id) == before


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("stored_position", "expected_position"),
    [
        pytest.param("in_chat\r\n\tsecondary", "in_chat secondary", id="crlf-tab"),
        pytest.param(
            "  in_chat\r\n\t  \u2028  secondary   slot  ",
            "in_chat secondary slot",
            id="unicode-line-separator-and-spaces",
        ),
        pytest.param("\u2028", "before_char", id="unicode-line-separator-only"),
        pytest.param(
            "after_char\r\n\t" + ("segment " * 20) + "\u2028end",
            "after_char " + ("segment " * 20) + "end",
            id="long-multiline-untruncated",
        ),
        pytest.param("", "before_char", id="empty"),
        pytest.param(" \r\n\t\u2028 ", "before_char", id="whitespace-only"),
        pytest.param("7", "7", id="numeric-string"),
        pytest.param(None, "before_char", id="legacy-none"),
        pytest.param(7, "before_char", id="legacy-int"),
    ],
)
async def test_lore_test_folds_entry_position(tmp_path, monkeypatch, stored_position, expected_position):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store.start_session(session_key)
    lorebook_id = "atlas-test-pos-0123456789abcdef"
    initial_position = stored_position if isinstance(stored_position, str) else "after_char"
    store.save_lorebook(
        ImportedLorebook(
            name="Atlas",
            source="atlas.json",
            raw={"name": "Atlas"},
            entries=(
                ImportedLorebookEntry(
                    id="moon",
                    title="Moon",
                    content="Content",
                    keys=("moon",),
                    position=initial_position,
                    insertion_order=0,
                ),
                ImportedLorebookEntry(
                    id="tide",
                    title="Tide",
                    content="Content",
                    keys=("tide",),
                    position=initial_position,
                    insertion_order=1,
                ),
                ImportedLorebookEntry(
                    id="off",
                    title="Off",
                    content="Content",
                    keys=("moon",),
                    enabled=False,
                    position=initial_position,
                    insertion_order=2,
                ),
            ),
            id=lorebook_id,
        )
    )
    store.set_session_lorebook(session_key, lorebook_id)
    original_list_entries = store.list_lorebook_entries
    stored_before = original_list_entries(lorebook_id)
    assert [row["position"] for row in stored_before] == [initial_position] * 3

    if not isinstance(stored_position, str):
        def list_with_legacy_position(book_id: str):
            rows = [dict(row) for row in original_list_entries(book_id)]
            for row in rows:
                row["position"] = stored_position
            return rows

        monkeypatch.setattr(store, "list_lorebook_entries", list_with_legacy_position)

    tested = await TavernRuntime(store).handle_command(
        RPCommand("lore", ["test", "moon"], "/rp lore test moon"),
        Event(),
    )

    assert tested.splitlines() == [
        "Lorebook test: 1 matched, 2 excluded, tokens: 1",
        "matched:",
        f"  + Moon: key match: moon | position={expected_position}",
        "excluded sample:",
        f"  - Tide: no primary key match | position={expected_position}",
        f"  - Off: disabled | position={expected_position}",
        "debug: /rp lore debug",
    ]
    assert original_list_entries(lorebook_id) == stored_before


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("regex_key", "expected_reason"),
    [
        pytest.param("moon\r\n\ttide", "key match: moon tide", id="crlf-tab"),
        pytest.param(
            "  moon\r\n\t  \u2028  \u2029  tide   ",
            "key match: moon tide",
            id="unicode-line-separators-and-spaces",
        ),
        pytest.param(
            "moon\r\n\t" + ("segment_" * 16) + "\u2028end",
            "key match: moon " + ("segment_" * 16) + " end",
            id="long-multiline-untruncated",
        ),
    ],
)
async def test_lore_test_folds_matched_regex_key_reason(tmp_path, regex_key, expected_reason):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store.start_session(session_key)
    lorebook_id = "atlas-test-match-reason-01234567"
    store.save_lorebook(
        ImportedLorebook(
            name="Atlas",
            source="atlas.json",
            raw={"name": "Atlas"},
            entries=(
                ImportedLorebookEntry(
                    id="moon",
                    title="Moon",
                    content="Content",
                    keys=(regex_key,),
                    regex=True,
                    insertion_order=0,
                ),
            ),
            id=lorebook_id,
        )
    )
    store.set_session_lorebook(session_key, lorebook_id)
    stored_before = store.list_lorebook_entries(lorebook_id)

    query_text = f"prefix{regex_key}suffix"
    direct_result = match_lorebook_entries(stored_before, query_text)
    assert len(direct_result.matches) == 1
    assert direct_result.matches[0].reason == f"key match: {regex_key}"

    tested = await TavernRuntime(store).handle_command(
        RPCommand("lore", ["test", query_text], f"/rp lore test {query_text}"),
        Event(),
    )

    assert tested.splitlines() == [
        "Lorebook test: 1 matched, 0 excluded, tokens: 1",
        "matched:",
        f"  + Moon: {expected_reason} | position=before_char",
        "debug: /rp lore debug",
    ]
    assert store.list_lorebook_entries(lorebook_id) == stored_before


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("bad_regex", "raw_separator", "expected_prefix"),
    [
        pytest.param("[z-\n]", "\n", "regex error: bad character range z-", id="lf-regex-error"),
        pytest.param("[\u2029-\u2028]", "\u2028", "regex error: bad character range -", id="unicode-sep-regex-error"),
    ],
)
async def test_lore_test_folds_excluded_regex_error_reason(tmp_path, bad_regex, raw_separator, expected_prefix):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store.start_session(session_key)
    lorebook_id = "atlas-test-err-reason-0123456789"
    store.save_lorebook(
        ImportedLorebook(
            name="Atlas",
            source="atlas.json",
            raw={"name": "Atlas"},
            entries=(
                ImportedLorebookEntry(
                    id="bad",
                    title="BadRegex",
                    content="Content",
                    keys=(bad_regex,),
                    regex=True,
                    insertion_order=0,
                ),
            ),
            id=lorebook_id,
        )
    )
    store.set_session_lorebook(session_key, lorebook_id)
    stored_before = store.list_lorebook_entries(lorebook_id)

    direct_result = match_lorebook_entries(stored_before, "moon")
    assert len(direct_result.excluded) == 1
    raw_reason = direct_result.excluded[0].reason
    assert raw_reason.startswith("regex error:")
    assert raw_separator in raw_reason
    expected_reason = " ".join(raw_reason.split())
    assert expected_reason.startswith(expected_prefix)

    tested = await TavernRuntime(store).handle_command(
        RPCommand("lore", ["test", "moon"], "/rp lore test moon"),
        Event(),
    )

    assert tested.splitlines() == [
        "Lorebook test: 0 matched, 1 excluded, tokens: 0",
        "matched: none",
        "excluded sample:",
        f"  - BadRegex: {expected_reason} | position=before_char",
        "debug: /rp lore debug",
    ]
    assert store.list_lorebook_entries(lorebook_id) == stored_before


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("raw_reason", "expected_reason"),
    [
        pytest.param("", "", id="empty"),
        pytest.param(" \r\n\t\u2028\u2029 ", "", id="whitespace-only"),
        pytest.param("\u2028", "", id="unicode-line-separator-only"),
        pytest.param(None, "", id="none"),
        pytest.param(0, "0", id="zero-int"),
        pytest.param(False, "False", id="bool-false"),
        pytest.param(7, "7", id="non-string-int"),
        pytest.param(
            "regex error:\r\n\t" + ("detail_" * 20) + "\u2028end",
            "regex error: " + ("detail_" * 20) + " end",
            id="long-multiline-synthetic-untruncated",
        ),
    ],
)
async def test_lore_test_folds_synthetic_match_reasons(tmp_path, monkeypatch, raw_reason, expected_reason):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store.start_session(session_key)
    lorebook_id = "atlas-test-synth-reason-0123456"
    store.save_lorebook(
        ImportedLorebook(
            name="Atlas",
            source="atlas.json",
            raw={"name": "Atlas"},
            entries=(
                ImportedLorebookEntry(
                    id="moon",
                    title="Moon",
                    content="Content",
                    keys=("moon",),
                    insertion_order=0,
                ),
            ),
            id=lorebook_id,
        )
    )
    store.set_session_lorebook(session_key, lorebook_id)
    stored_before = store.list_lorebook_entries(lorebook_id)

    def fake_match_lorebook_entries(entries, text, **kwargs):
        return LoreMatchResult(
            matches=(LoreMatch("moon", "Moon", True, raw_reason, position="before_char"),),
            excluded=(LoreMatch("tide", "Tide", False, raw_reason, position="after_char"),),
            token_budget=1,
        )

    monkeypatch.setattr(runtime_lore, "match_lorebook_entries", fake_match_lorebook_entries)

    tested = await TavernRuntime(store).handle_command(
        RPCommand("lore", ["test", "moon"], "/rp lore test moon"),
        Event(),
    )

    assert tested.splitlines() == [
        "Lorebook test: 1 matched, 1 excluded, tokens: 1",
        "matched:",
        f"  + Moon: {expected_reason} | position=before_char",
        "excluded sample:",
        f"  - Tide: {expected_reason} | position=after_char",
        "debug: /rp lore debug",
    ]
    assert store.list_lorebook_entries(lorebook_id) == stored_before


@pytest.mark.asyncio
async def test_lore_runtime_import_list_use_test_debug(tmp_path):
    path = tmp_path / "atlas.json"
    path.write_text(json.dumps({
        "name": "Atlas",
        "entries": [{"comment": "Moon", "content": "The moon is cracked.", "keys": ["moon"]}],
    }), encoding="utf-8")
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.start_session("telegram:chat:chat-1:thread:main:user:user-1")
    runtime = TavernRuntime(store)

    imported = await runtime.handle_command(RPCommand("lore", ["import", str(path)], "/rp lore import"), Event())
    listed = await runtime.handle_command(RPCommand("lore", ["list"], "/rp lore list"), Event())
    bound = await runtime.handle_command(RPCommand("lore", ["use", "Atlas"], "/rp lore use Atlas"), Event())
    tested = await runtime.handle_command(RPCommand("lore", ["test", "moon"], "/rp lore test moon"), Event())
    debug = await runtime.handle_command(RPCommand("lore", ["debug"], "/rp lore debug"), Event())
    cleared = await runtime.handle_command(RPCommand("lore", ["clear"], "/rp lore clear"), Event())

    assert "Imported ST lorebook" in imported
    assert "Atlas" in listed
    stored = store.list_lorebooks()
    assert stored[0]["source"] == str(path)
    list_row = next(line for line in listed.splitlines() if f"({stored[0]['id']})" in line)
    assert f"source: {mobile_preview(str(path), 48)}:" in list_row
    assert "lorebook bound" in bound
    assert "Moon" in tested and "matched:" in tested
    assert "+ Moon: key match: moon" in tested
    assert "debug: /rp lore debug" in tested
    assert "keys=['moon']" in debug
    assert "lorebook cleared" in cleared
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")["lorebook_id"] is None


@pytest.mark.asyncio
async def test_lore_list_previews_newline_and_blank_sources(tmp_path):
    """换行超长来源与纯空白来源在列表和详情中均保持单行，存储中的完整来源和 ID 不变。"""
    store = TavernStore(tmp_path / "tavern.sqlite3")
    long_source = "lorebooks/river\r\n\t  " + ("pilot " * 12) + "atlas.json"
    blank_source = " \r\n\t "
    visible = " ".join(long_source.split())
    assert "\n" in long_source
    assert len(visible) > 48
    assert not blank_source.strip()
    long_id = "lb-long-source-0123456789abcdef"
    blank_id = "lb-blank-source-0123456789abcdef"
    store.save_lorebook(
        ImportedLorebook(name="River Atlas", source=long_source, raw={}, entries=(), id=long_id)
    )
    store.save_lorebook(
        ImportedLorebook(name="Blank Source", source=blank_source, raw={}, entries=(), id=blank_id)
    )
    runtime = TavernRuntime(store)

    listed = await runtime.handle_command(RPCommand("lore", ["list"], "/rp lore list"), Event())
    inspected_long = await runtime.handle_command(
        RPCommand("lore", ["inspect", long_id], f"/rp lore inspect {long_id}"), Event()
    )
    inspected_blank = await runtime.handle_command(
        RPCommand("lore", ["inspect", blank_id], f"/rp lore inspect {blank_id}"), Event()
    )

    lines = listed.splitlines()
    assert lines[0] == "Hermes Tavern lorebooks:"
    rows = lines[1:]
    assert len(rows) == 2
    by_name = {line.split(" (", 1)[0].removeprefix("  "): line for line in rows}
    preview = mobile_preview(long_source, 48)
    long_line = by_name["River Atlas"]
    blank_line = by_name["Blank Source"]
    assert long_line.split("source: ", 1)[1].split(":", 1)[0] == preview
    assert f"source: {preview}:" in long_line
    assert long_source not in long_line
    assert "\n" not in long_line and "\n" not in blank_line
    assert "source: :" in blank_line
    assert f"({long_id})" in long_line
    assert f"({blank_id})" in blank_line
    assert inspected_long.splitlines() == [
        f"Lorebook: River Atlas ({long_id[:8]})",
        f"source: {visible}",
        "entries: 0 total, 0 enabled, 0 constant, 0 regex",
        "showing entries 0-0 of 0 (page 1/1)",
        f"use: /rp lore use {long_id[:8]}",
        "test: /rp lore test <message>",
    ]
    assert inspected_blank.splitlines() == [
        f"Lorebook: Blank Source ({blank_id[:8]})",
        "source: ",
        "entries: 0 total, 0 enabled, 0 constant, 0 regex",
        "showing entries 0-0 of 0 (page 1/1)",
        f"use: /rp lore use {blank_id[:8]}",
        "test: /rp lore test <message>",
    ]
    assert store.get_lorebook(long_id)["id"] == long_id
    assert store.get_lorebook(blank_id)["id"] == blank_id
    assert store.get_lorebook(long_id)["source"] == long_source
    assert store.get_lorebook(blank_id)["source"] == blank_source


@pytest.mark.asyncio
async def test_lore_inspect_preserves_missing_source_fallback(tmp_path, monkeypatch):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    lorebook_id = "lb-missing-source-0123456789abcdef"
    store.save_lorebook(
        ImportedLorebook(name="Missing Source", source="placeholder.json", raw={}, entries=(), id=lorebook_id)
    )
    original_get_lorebook = store.get_lorebook

    def get_without_source(ref: str):
        row = original_get_lorebook(ref)
        if row is None:
            return None
        row = dict(row)
        row.pop("source", None)
        return row

    monkeypatch.setattr(store, "get_lorebook", get_without_source)
    response = await TavernRuntime(store).handle_command(
        RPCommand("lore", ["inspect", lorebook_id], f"/rp lore inspect {lorebook_id}"), Event()
    )

    assert response.splitlines() == [
        f"Lorebook: Missing Source ({lorebook_id[:8]})",
        "source: imported",
        "entries: 0 total, 0 enabled, 0 constant, 0 regex",
        "showing entries 0-0 of 0 (page 1/1)",
        f"use: /rp lore use {lorebook_id[:8]}",
        "test: /rp lore test <message>",
    ]


@pytest.mark.asyncio
async def test_lore_list_folds_names(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    long_id = "lb-long-name-0123456789abcdef"
    blank_id = "lb-blank-name-0123456789abcdef"
    empty_id = "lb-empty-name-0123456789abcdef"
    raw_name = (
        "  River Atlas\r\n\tfor the Northern Expedition and its Long-Forgotten Observatory "
        "with Field Notes on the Flooded Archives and the Cartographers of the Upper Valley  "
    )
    display_name = (
        "River Atlas for the Northern Expedition and its Long-Forgotten Observatory "
        "with Field Notes on the Flooded Archives and the Cartographers of the Upper Valley"
    )
    blank_name = " \r\n\t "
    store.save_lorebook(ImportedLorebook(
        id=long_id,
        name=raw_name,
        source="lorebooks/atlas.json",
        raw={},
        entries=(
            ImportedLorebookEntry(id="river", title="River", content="River lore"),
            ImportedLorebookEntry(id="moon", title="Moon", content="Moon lore", enabled=False),
        ),
    ))
    store.save_lorebook(ImportedLorebook(
        id=blank_id, name=blank_name, source="blank.json", raw={}, entries=(),
    ))
    store.save_lorebook(ImportedLorebook(
        id=empty_id, name="", source="empty.json", raw={}, entries=(),
    ))

    listed = await TavernRuntime(store).handle_command(
        RPCommand("lore", ["list"], "/rp lore list"), Event(),
    )

    header, *rows = listed.splitlines()
    assert header == "Hermes Tavern lorebooks:"
    assert sorted(rows) == sorted([
        f"  {display_name} ({long_id}) source: lorebooks/atlas.json: 2 entries, 1 enabled",
        f"  untitled ({blank_id}) source: blank.json: 0 entries, 0 enabled",
        f"  untitled ({empty_id}) source: empty.json: 0 entries, 0 enabled",
    ])
    names = {row["id"]: row["name"] for row in store.list_lorebooks()}
    assert names == {long_id: raw_name, blank_id: blank_name, empty_id: ""}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("raw_name", "display_name"),
    [
        pytest.param(
            "  River Atlas\r\n\t for the Northern Expedition and its Long-Forgotten Observatory "
            "with Field Notes on the Flooded Archives and the Cartographers of the Upper Valley  ",
            "River Atlas for the Northern Expedition and its Long-Forgotten Observatory "
            "with Field Notes on the Flooded Archives and the Cartographers of the Upper Valley",
            id="long-multiline",
        ),
        pytest.param("", "untitled", id="empty"),
        pytest.param(" \r\n\t ", "untitled", id="whitespace-only"),
    ],
)
async def test_lore_inspect_folds_name(tmp_path, raw_name, display_name):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    lorebook_id = "atlas-0123456789abcdef"
    store.save_lorebook(ImportedLorebook(
        id=lorebook_id,
        name=raw_name,
        source="atlas.json",
        raw={"name": raw_name},
        entries=(ImportedLorebookEntry(
            id="moon", title="Moon", content="The moon is cracked.",
            keys=("moon",), position="after_char", insertion_order=7,
        ),),
    ))
    stored_before = store.get_lorebook(lorebook_id)
    assert stored_before is not None
    assert stored_before["id"] == lorebook_id
    assert stored_before["name"] == raw_name

    response = await TavernRuntime(store).handle_command(
        RPCommand("lore", ["inspect", lorebook_id], f"/rp lore inspect {lorebook_id}"), Event(),
    )

    short_id = lorebook_id[:8]
    assert response.splitlines() == [
        f"Lorebook: {display_name} ({short_id})",
        "source: atlas.json",
        "entries: 1 total, 1 enabled, 0 constant, 0 regex",
        "showing entries 1-1 of 1 (page 1/1)",
        "  - Moon [enabled]: keys=[moon] — The moon is cracked. | position=after_char | order=7",
        f"use: /rp lore use {short_id}",
        "test: /rp lore test <message>",
    ]
    assert store.get_lorebook(lorebook_id) == stored_before


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("raw_name", "display_name"),
    [
        (
            "  River Atlas\r\n\tfor the Northern Expedition and its Long-Forgotten Observatory  ",
            "River Atlas for the Northern Expedition and its Long-Forgotten Observatory",
        ),
        ("", "untitled"),
        (" \r\n\t ", "untitled"),
    ],
)
async def test_lore_use_folds_name(tmp_path, raw_name, display_name):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store.start_session(session_key)
    lorebook_id = "bind-atlas-0123456789abcdef"
    store.save_lorebook(ImportedLorebook(
        id=lorebook_id,
        name=raw_name,
        source="atlas.json",
        raw={"name": raw_name},
        entries=(ImportedLorebookEntry(id="moon", title="Moon", content="Moon", keys=("moon",)),),
    ))
    stored_before = store.get_lorebook(lorebook_id)
    assert stored_before is not None and stored_before["name"] == raw_name

    response = await TavernRuntime(store).handle_command(
        RPCommand("lore", ["use", lorebook_id], f"/rp lore use {lorebook_id}"), Event(),
    )

    assert response.splitlines() == [
        f"Hermes Tavern lorebook bound: {display_name} ({lorebook_id})",
        "enabled entries: 1",
    ]
    assert store.get_lorebook(lorebook_id) == stored_before
    assert _parse_session_from_runtime(TavernRuntime(store), session_key)["lorebook_id"] == lorebook_id


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("relative_path", "message"),
    [
        ("missing.json", "Lorebook file not found: {path}"),
        ("invalid-utf8.json/child.json", "Lorebook file not found: {path}"),
        ("invalid-utf8.json", "Lorebook import failed: save the file as UTF-8 and try again."),
        ("malformed.json", "Lorebook import failed: invalid JSON at line 2, column 3."),
        ("scalar.json", "Lorebook import failed: Lorebook JSON must contain an object or an array."),
    ],
)
async def test_lore_runtime_import_file_errors_leave_storage_empty(tmp_path, relative_path, message):
    (tmp_path / "invalid-utf8.json").write_bytes(b"\xff")
    (tmp_path / "malformed.json").write_text("{\n  broken}", encoding="utf-8")
    (tmp_path / "scalar.json").write_text("null", encoding="utf-8")
    path = tmp_path / relative_path
    store = TavernStore(tmp_path / "tavern.sqlite3")
    runtime = TavernRuntime(store)

    response = await runtime.handle_command(
        RPCommand("lore", ["import", str(path)], "/rp lore import"), Event(),
    )

    assert response == message.format(path=path)
    assert store.list_lorebooks() == []
    assert store.get_lorebook("last") is None


@pytest.mark.asyncio
async def test_lore_runtime_import_deeply_nested_json_preserves_storage(tmp_path):
    path = tmp_path / "deep.json"
    depth = sys.getrecursionlimit() + 1
    path.write_text("[" * depth + "null" + "]" * depth, encoding="utf-8")
    store = TavernStore(tmp_path / "tavern.sqlite3")
    existing_id = store.save_lorebook(import_st_lorebook_json({"name": "Atlas", "entries": []}))
    existing_lorebooks = store.list_lorebooks()
    existing_last = store.get_lorebook("last")
    assert existing_last is not None and existing_last["id"] == existing_id
    runtime = TavernRuntime(store)

    response = await runtime.handle_command(
        RPCommand("lore", ["import", str(path)], "/rp lore import"), Event(),
    )

    assert response == "Lorebook import failed: JSON is nested too deeply. Reduce nesting and try again."
    assert store.list_lorebooks() == existing_lorebooks
    assert store.get_lorebook("last") == existing_last


@pytest.mark.asyncio
async def test_lore_runtime_import_permission_error_leaves_storage_empty(tmp_path, monkeypatch):
    path = tmp_path / "atlas.json"
    path.write_text('{"name": "Atlas", "entries": []}', encoding="utf-8")
    store = TavernStore(tmp_path / "tavern.sqlite3")
    runtime = TavernRuntime(store)
    read_text = Path.read_text

    def deny_lorebook_read(file, *args, **kwargs):
        if file == path:
            raise PermissionError("permission denied")
        return read_text(file, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", deny_lorebook_read)
    response = await runtime.handle_command(
        RPCommand("lore", ["import", str(path)], "/rp lore import"), Event(),
    )

    assert response == "Lorebook import failed: unable to read the file."
    assert store.list_lorebooks() == []
    assert store.get_lorebook("last") is None


@pytest.mark.asyncio
async def test_lore_runtime_honors_disabled_selective_filter(tmp_path):
    path = tmp_path / "world-info.json"
    path.write_text(json.dumps({
        "name": "Atlas",
        "entries": {
            str(uid): {
                "uid": uid,
                "comment": title,
                "content": "The moon is cracked.",
                "key": ["moon"],
                "keysecondary": ["night"],
                **flags,
            }
            for uid, (title, flags) in enumerate([
                ("Filter off", {"selective": False}),
                ("Filter on", {"selective": True}),
                ("Legacy filter", {}),
            ])
        },
    }), encoding="utf-8")
    db_path = tmp_path / "tavern.sqlite3"
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store = TavernStore(db_path)
    store.start_session(session_key)
    runtime = TavernRuntime(store)
    event = Event()
    imported = await runtime.handle_command(
        RPCommand("lore", ["import", str(path)], "/rp lore import"), event,
    )
    bound = await runtime.handle_command(
        RPCommand("lore", ["use", "Atlas"], "/rp lore use Atlas"), event,
    )
    assert "Imported ST lorebook: Atlas" in imported
    assert "lorebook bound" in bound

    store = TavernStore(db_path)
    runtime = TavernRuntime(store)
    primary = await runtime.handle_command(
        RPCommand("lore", ["test", "moon"], "/rp lore test moon"), event,
    )
    assert "+ Filter off: key match: moon" in primary
    assert "- Filter on: secondary key filter miss" in primary
    assert "- Legacy filter: secondary key filter miss" in primary

    secondary = await runtime.handle_command(
        RPCommand("lore", ["test", "night"], "/rp lore test night"), event,
    )
    both = await runtime.handle_command(
        RPCommand("lore", ["test", "moon", "night"], "/rp lore test moon night"), event,
    )
    for title in ("Filter off", "Filter on", "Legacy filter"):
        assert f"- {title}: no primary key match" in secondary
        assert f"+ {title}: key match: moon" in both

    book = store.get_lorebook("Atlas")
    assert book is not None
    entries = store.list_lorebook_entries(book["id"])
    assert [json.loads(entry["secondary_keys_json"]) for entry in entries] == [["night"]] * 3


@pytest.mark.asyncio
async def test_lore_runtime_honors_persisted_selective_logic(tmp_path):
    path = tmp_path / "world-info.json"
    path.write_text(json.dumps({
        "name": "Atlas",
        "entries": {
            str(uid): {
                "uid": uid,
                "comment": title,
                "content": "The moon is cracked.",
                "key": ["moon"],
                "keysecondary": ["night", "sky"],
                **flags,
            }
            for uid, (title, flags) in enumerate([
                ("Logic any", {"selectiveLogic": 0}),
                ("Logic not all", {"selectiveLogic": 1}),
                ("Logic not any", {"selectiveLogic": 2}),
                ("Logic all", {"selectiveLogic": 3}),
                ("Logic off", {"selective": False, "selectiveLogic": 2}),
                ("Logic bool", {"selectiveLogic": True}),
            ])
        },
    }), encoding="utf-8")
    db_path = tmp_path / "tavern.sqlite3"
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store = TavernStore(db_path)
    store.start_session(session_key)
    runtime = TavernRuntime(store)
    event = Event()
    imported = await runtime.handle_command(
        RPCommand("lore", ["import", str(path)], "/rp lore import"), event,
    )
    bound = await runtime.handle_command(
        RPCommand("lore", ["use", "Atlas"], "/rp lore use Atlas"), event,
    )
    assert "Imported ST lorebook: Atlas" in imported
    assert "lorebook bound" in bound

    store = TavernStore(db_path)
    runtime = TavernRuntime(store)
    primary = await runtime.handle_command(
        RPCommand("lore", ["test", "moon"], "/rp lore test moon"), event,
    )
    assert "+ Logic not any: key match: moon" in primary
    assert "+ Logic not all: key match: moon" in primary
    assert "+ Logic off: key match: moon" in primary
    assert "- Logic any: secondary key filter miss" in primary
    assert "- Logic bool: secondary key filter miss" in primary
    assert "- Logic all: secondary key filter miss (all)" in primary

    both = await runtime.handle_command(
        RPCommand("lore", ["test", "moon", "night"], "/rp lore test moon night"), event,
    )
    assert "+ Logic any: key match: moon" in both
    assert "+ Logic not all: key match: moon" in both
    assert "+ Logic off: key match: moon" in both
    assert "+ Logic bool: key match: moon" in both
    assert "- Logic not any: secondary key filter miss (not any)" in both
    assert "- Logic all: secondary key filter miss (all)" in both

    complete = await runtime.handle_command(
        RPCommand("lore", ["test", "moon", "night", "sky"], "/rp lore test moon night sky"), event,
    )
    assert "+ Logic all: key match: moon" in complete
    assert "- Logic not all: secondary key filter miss (not all)" in complete

    primary_lines = primary.splitlines()
    assert "  - Logic any: secondary key filter miss | selective-logic=any | position=before_char" in primary_lines
    assert "  + Logic not all: key match: moon | selective-logic=not-all | position=before_char" in primary_lines
    assert "  + Logic not any: key match: moon | selective-logic=not-any | position=before_char" in primary_lines
    assert "  - Logic all: secondary key filter miss (all) | selective-logic=all | position=before_char" in primary_lines
    assert "  + Logic off: key match: moon | secondary-filter=off | position=before_char" in primary_lines
    assert "  - Logic bool: secondary key filter miss | selective-logic=any | position=before_char" in primary_lines
    assert "selective-logic" not in next(line for line in primary_lines if "Logic off:" in line)
    both_lines = both.splitlines()
    assert "  - Logic not any: secondary key filter miss (not any) | selective-logic=not-any | position=before_char" in both_lines
    assert "  + Logic bool: key match: moon | selective-logic=any | position=before_char" in both_lines
    complete_lines = complete.splitlines()
    assert "  - Logic not all: secondary key filter miss (not all) | selective-logic=not-all | position=before_char" in complete_lines
    assert "  + Logic all: key match: moon | selective-logic=all | position=before_char" in complete_lines

    book = store.get_lorebook("Atlas")
    assert book is not None
    inspected = await runtime.handle_command(
        RPCommand("lore", ["inspect", "Atlas", "20"], "/rp lore inspect Atlas 20"), event,
    )
    debugged = await runtime.handle_command(
        RPCommand("lore", ["debug"], "/rp lore debug"), event,
    )
    for label, logic in (
        ("Logic any", "any"),
        ("Logic not all", "not-all"),
        ("Logic not any", "not-any"),
        ("Logic all", "all"),
        ("Logic bool", "any"),
    ):
        assert f"{label} [enabled, secondary=2, selective-logic={logic}]:" in inspected
        assert (
            f"  - {label}: enabled, keys=['moon'], secondary=2, selective-logic={logic}, "
            "secondary-keys=['night', 'sky'], order="
        ) in debugged
    assert "Logic off [enabled, secondary=2, secondary-filter=off]:" in inspected
    assert "selective-logic" not in next(
        line for line in inspected.splitlines() if line.startswith("  - Logic off")
    )
    off_debug = next(line for line in debugged.splitlines() if "Logic off:" in line)
    assert "secondary-filter=off" in off_debug
    assert "selective-logic" not in off_debug
    bool_lines = [line for line in inspected.splitlines() + debugged.splitlines() if "Logic bool" in line]
    assert bool_lines
    assert all("selective-logic=any" in line for line in bool_lines)
    assert all("not-all" not in line and "not-any" not in line for line in bool_lines)


@pytest.mark.asyncio
async def test_lore_test_omits_secondary_filter_state_before_filter_evaluation(tmp_path, monkeypatch):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store.start_session(session_key)
    filler = "x" * 4800
    entries = (
        ImportedLorebookEntry(
            id="disabled", title="Disabled", content="Content", keys=("moon",),
            secondary_keys=("night",), enabled=False, raw={"selectiveLogic": 1},
        ),
        ImportedLorebookEntry(
            id="empty", title="Empty", content="   ", keys=("moon",),
            secondary_keys=("night",), raw={"selectiveLogic": 2},
        ),
        ImportedLorebookEntry(
            id="zero", title="Zero", content="Content", keys=("moon",),
            secondary_keys=("night",), probability=0.0, raw={"selectiveLogic": 3},
        ),
        ImportedLorebookEntry(
            id="constant", title="Constant", content="Content", keys=("moon",),
            secondary_keys=("night",), constant=True, raw={"selective": False, "selectiveLogic": 3},
        ),
        ImportedLorebookEntry(
            id="miss", title="Primary Miss", content="Content", keys=("tide",),
            secondary_keys=("night",), raw={"selectiveLogic": 3},
        ),
        ImportedLorebookEntry(
            id="partial", title="Partial", content="Content", keys=("moon",),
            secondary_keys=("night", "sky"), raw={"selectiveLogic": 1},
        ),
        ImportedLorebookEntry(
            id="chance", title="Chance", content="Hit", keys=("moon",),
            secondary_keys=("night",), priority=1, probability=0.5,
            raw={"selectiveLogic": 3},
        ),
        ImportedLorebookEntry(
            id="off", title="Filter Off", content="Content", keys=("moon",),
            secondary_keys=("night",), raw={"selective": False, "selectiveLogic": 3},
        ),
        ImportedLorebookEntry(
            id="budget", title="Budget", content=filler, keys=("moon",),
            secondary_keys=("night",), priority=-1, raw={"selectiveLogic": 3},
        ),
        ImportedLorebookEntry(
            id="budget-off", title="Budget Off", content=filler, keys=("moon",),
            secondary_keys=("night",), priority=-2,
            raw={"selective": False, "selectiveLogic": 3},
        ),
    )
    lorebook_id = store.save_lorebook(
        ImportedLorebook(name="Atlas", source="test", raw={"name": "Atlas"}, entries=entries, id="atlas")
    )
    store.set_session_lorebook(session_key, lorebook_id)
    runtime = TavernRuntime(store)
    event = Event()

    def always_miss(_self):
        return 1.0

    monkeypatch.setattr(random.Random, "random", always_miss)
    probability = await runtime.handle_command(
        RPCommand("lore", ["test", "moon"], "/rp lore test moon"), event,
    )
    monkeypatch.undo()

    excluded = await runtime.handle_command(
        RPCommand("lore", ["test", "moon"], "/rp lore test moon"), event,
    )
    partial = await runtime.handle_command(
        RPCommand("lore", ["test", "moon", "night", "sky"], "/rp lore test moon night sky"), event,
    )
    monkeypatch.setattr(random.Random, "random", always_miss)
    overflow = await runtime.handle_command(
        RPCommand("lore", ["test", "moon", "night", "sky"], "/rp lore test moon night sky"), event,
    )
    monkeypatch.undo()

    early = probability.splitlines()
    assert "  - Disabled: disabled | position=before_char" in early
    assert "  - Empty: empty content | position=before_char" in early
    assert "  - Zero: probability=0 | position=before_char" in early
    for title in ("Disabled", "Empty", "Zero"):
        line = next(item for item in early if f"{title}:" in item)
        assert "selective-logic" not in line
        assert "secondary-filter" not in line

    excluded_lines = excluded.splitlines()
    assert "  + Constant: constant | position=before_char" in excluded_lines
    assert "secondary-filter=off" not in next(line for line in excluded_lines if "Constant:" in line)
    assert "  - Primary Miss: no primary key match | position=before_char" in excluded_lines
    assert "selective-logic=all" not in next(line for line in excluded_lines if "Primary Miss:" in line)

    partial_lines = partial.splitlines()
    assert (
        "  - Partial: secondary key filter miss (not all) | selective-logic=not-all | position=before_char"
        in partial_lines
    )
    assert "  + Filter Off: key match: moon | secondary-filter=off | position=before_char" in partial_lines

    overflow_lines = overflow.splitlines()
    assert (
        "  - Chance: probability miss (0.5) | selective-logic=all | position=before_char"
        in overflow_lines
    )
    assert "  - Budget: token budget exceeded | selective-logic=all | position=before_char" in overflow_lines
    assert (
        "  - Budget Off: token budget exceeded | secondary-filter=off | position=before_char"
        in overflow_lines
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("keys_json", "regex", "expected_prefix"),
    [
        pytest.param(json.dumps([["moon"]]), False, "invalid key nesting", id="primary-invalid-nesting"),
        pytest.param(json.dumps(["(a+)+"]), True, "regex rejected:", id="primary-regex-rejected"),
        pytest.param(json.dumps(["[z-\\n]"]), True, "regex error:", id="primary-regex-error"),
    ],
)
async def test_lore_test_omits_secondary_state_for_primary_failures(
    tmp_path, keys_json, regex, expected_prefix,
):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store.start_session(session_key)
    lorebook_id = "atlas-primary-failure-0123456789"
    store.save_lorebook(
        ImportedLorebook(
            name="Atlas",
            source="test",
            raw={"name": "Atlas"},
            entries=(
                ImportedLorebookEntry(
                    id="primary-failure",
                    title="Primary Failure",
                    content="Content",
                    keys=("moon",),
                    secondary_keys=("night",),
                    regex=regex,
                    raw={"selectiveLogic": 3},
                ),
            ),
            id=lorebook_id,
        )
    )
    with store.connect() as conn:
        conn.execute(
            "UPDATE lorebook_entries SET keys_json = ? WHERE lorebook_id = ?",
            (keys_json, lorebook_id),
        )
    store.set_session_lorebook(session_key, lorebook_id)
    stored = store.list_lorebook_entries(lorebook_id)
    direct_result = match_lorebook_entries(stored, "moon")
    assert len(direct_result.excluded) == 1
    reason = " ".join(direct_result.excluded[0].reason.split())
    assert reason.startswith(expected_prefix)
    assert not direct_result.excluded[0].secondary_filter_reached

    tested = await TavernRuntime(store).handle_command(
        RPCommand("lore", ["test", "moon"], "/rp lore test moon"), Event(),
    )

    failure_line = next(line for line in tested.splitlines() if "Primary Failure:" in line)
    assert failure_line == f"  - Primary Failure: {reason} | position=before_char"
    assert "selective-logic=" not in failure_line
    assert "secondary-filter=" not in failure_line


@pytest.mark.asyncio
async def test_lore_test_keeps_plain_line_without_usable_secondary_keys(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store.start_session(session_key)
    entries = (
        ImportedLorebookEntry(
            id="plain", title="Plain", content="Content", keys=("moon",),
        ),
        ImportedLorebookEntry(
            id="blank", title="Blank", content="Content", keys=("moon",),
            secondary_keys=(" ", ""), raw={"selective": False},
        ),
        ImportedLorebookEntry(
            id="miss", title="Miss", content="Content", keys=("tide",),
            secondary_keys=(" ",), raw={"selectiveLogic": 2},
        ),
    )
    lorebook_id = store.save_lorebook(
        ImportedLorebook(name="Atlas", source="test", raw={"name": "Atlas"}, entries=entries, id="atlas")
    )
    store.set_session_lorebook(session_key, lorebook_id)

    tested = await TavernRuntime(store).handle_command(
        RPCommand("lore", ["test", "moon"], "/rp lore test moon"), Event(),
    )

    lines = tested.splitlines()
    assert lines[0] == "Lorebook test: 2 matched, 1 excluded, tokens: 2"
    assert "  + Plain: key match: moon | position=before_char" in lines
    assert "  + Blank: key match: moon | position=before_char" in lines
    assert "  - Miss: no primary key match | position=before_char" in lines
    assert lines[-1] == "debug: /rp lore debug"
    assert "secondary-filter=" not in tested
    assert "selective-logic=" not in tested
    assert "secondary-keys=" not in tested


@pytest.mark.asyncio
async def test_lore_runtime_export_usage_and_not_found(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    runtime = TavernRuntime(store)
    event = Event()

    usage = await runtime.handle_command(RPCommand("lore", ["export"], "/rp lore export"), event)
    not_found = await runtime.handle_command(RPCommand("lore", ["export", "missing"], "/rp lore export missing"), event)

    assert usage == "Usage: /rp lore export <lorebook>"
    assert not_found == "Lorebook not found: missing"


@pytest.mark.asyncio
async def test_lore_runtime_export_uses_raw_json(monkeypatch, tmp_path):
    home = tmp_path / "home with space"
    monkeypatch.setenv("HERMES_HOME", str(home))
    store = TavernStore(tmp_path / "tavern.sqlite3")
    runtime = TavernRuntime(store)
    event = Event()

    raw_payload = {
        "title": "raw-lorebook",
        "extension": {"layout": [1, {"custom": True}]},
        "entries": [
            {"comment": "Moon", "content": "The moon is present.", "keys": ["moon"], "id": "x", "enabled": True},
        ],
    }
    lorebook = ImportedLorebook(
        name="AtlasRaw",
        source="raw-json",
        raw=raw_payload,
        entries=(
            ImportedLorebookEntry(
                id="entry-1",
                title="Moon",
                content="The moon is present.",
                keys=("moon",),
                secondary_keys=("lunar",),
            ),
        ),
        id="AtlasRaw-id",
    )
    lorebook_id = store.save_lorebook(lorebook)
    assert store.set_lorebook_entry_enabled(f"{lorebook_id}:entry-1", False)

    response = await runtime.handle_command(RPCommand("lore", ["export", "AtlasRaw"], "/rp lore export AtlasRaw"), event)
    path = _extract_export_path(response)
    data = json.loads(path.read_text(encoding="utf-8"))

    assert data == raw_payload
    assert path.exists()
    assert str(path).startswith(str(home))
    assert f'file: {path}' in response
    assert f'MEDIA:"{path}"' in response


@pytest.mark.asyncio
async def test_lore_runtime_native_raw_export_preserves_extensions_and_selective_logic(monkeypatch, tmp_path):
    home = tmp_path / "home with space"
    monkeypatch.setenv("HERMES_HOME", str(home))
    cases = [
        ("Logic any", {"selectiveLogic": 0}),
        ("Logic not all", {"selectiveLogic": 1}),
        ("Logic not any", {"selectiveLogic": 2}),
        ("Logic all", {"selectiveLogic": 3}),
        ("Logic off", {"selective": False, "selectiveLogic": 2}),
        ("Logic bool", {"selectiveLogic": True}),
    ]
    raw_payload = {
        "name": "Native Atlas",
        "extensions": {
            "book": {"source": "native", "revision": 1},
            "missing_control": None,
            "false_control": False,
            "zero_control": 0,
            "true_control": True,
            "one_control": 1,
        },
        "entries": {
            str(uid): {
                "uid": uid,
                "comment": title,
                "content": "The moon is cracked.",
                "key": ["moon"],
                "keysecondary": ["night", "sky"],
                "enabled": True,
                "extensions": {
                    "entry": title,
                    "logic": flags.get("selectiveLogic"),
                    "absent_marker": None,
                    "disabled_marker": False,
                    "zero_marker": 0,
                    "enabled_marker": True,
                    "one_marker": 1,
                },
                **flags,
            }
            for uid, (title, flags) in enumerate(cases)
        },
    }
    snapshot = json.loads(json.dumps(raw_payload, ensure_ascii=False, sort_keys=True, allow_nan=False))
    export_bytes = json.dumps(
        snapshot, ensure_ascii=False, indent=2, allow_nan=False,
    ).encode("utf-8")
    db_path = tmp_path / "native.sqlite3"
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store = TavernStore(db_path)
    store.start_session(session_key)
    lorebook_id = store.save_lorebook(
        ImportedLorebook(
            name="Native Atlas",
            source="native-json",
            raw=raw_payload,
            entries=tuple(
                ImportedLorebookEntry(
                    id=str(uid),
                    title=title,
                    content="The moon is cracked.",
                    keys=("moon",),
                    secondary_keys=("night", "sky"),
                    raw=raw_payload["entries"][str(uid)],
                )
                for uid, (title, _flags) in enumerate(cases)
            ),
            id="native-atlas",
        )
    )
    assert store.set_lorebook_entry_enabled(f"{lorebook_id}:0", False)

    response = await TavernRuntime(store).handle_command(
        RPCommand("lore", ["export", lorebook_id], f"/rp lore export {lorebook_id}"), Event(),
    )
    export_path = _extract_export_path(response)
    assert export_path.read_bytes() == export_bytes
    assert snapshot == raw_payload
    assert _canonical_json(json.loads(export_bytes.decode("utf-8"))) == _canonical_json(snapshot)

    fresh = TavernStore(tmp_path / "reimport.sqlite3")
    fresh.start_session(session_key)
    runtime = TavernRuntime(fresh)
    event = Event()
    imported = await runtime.handle_command(
        RPCommand("lore", ["import", str(export_path)], "/rp lore import"), event,
    )
    bound = await runtime.handle_command(
        RPCommand("lore", ["use", "Native Atlas"], "/rp lore use Native Atlas"), event,
    )
    assert "Imported ST lorebook: Native Atlas" in imported
    assert "lorebook bound" in bound

    fresh = TavernStore(tmp_path / "reimport.sqlite3")
    runtime = TavernRuntime(fresh)
    probes = {
        ("moon",): [
            ("Logic any", "- Logic any: secondary key filter miss | selective-logic=any | position=before_char"),
            ("Logic not all", "+ Logic not all: key match: moon | selective-logic=not-all | position=before_char"),
            ("Logic not any", "+ Logic not any: key match: moon | selective-logic=not-any | position=before_char"),
            ("Logic all", "- Logic all: secondary key filter miss (all) | selective-logic=all | position=before_char"),
            ("Logic off", "+ Logic off: key match: moon | secondary-filter=off | position=before_char"),
            ("Logic bool", "- Logic bool: secondary key filter miss | selective-logic=any | position=before_char"),
        ],
        ("moon", "night"): [
            ("Logic any", "+ Logic any: key match: moon | selective-logic=any | position=before_char"),
            ("Logic not all", "+ Logic not all: key match: moon | selective-logic=not-all | position=before_char"),
            ("Logic not any", "- Logic not any: secondary key filter miss (not any) | selective-logic=not-any | position=before_char"),
            ("Logic all", "- Logic all: secondary key filter miss (all) | selective-logic=all | position=before_char"),
            ("Logic off", "+ Logic off: key match: moon | secondary-filter=off | position=before_char"),
            ("Logic bool", "+ Logic bool: key match: moon | selective-logic=any | position=before_char"),
        ],
        ("moon", "night", "sky"): [
            ("Logic any", "+ Logic any: key match: moon | selective-logic=any | position=before_char"),
            ("Logic not all", "- Logic not all: secondary key filter miss (not all) | selective-logic=not-all | position=before_char"),
            ("Logic not any", "- Logic not any: secondary key filter miss (not any) | selective-logic=not-any | position=before_char"),
            ("Logic all", "+ Logic all: key match: moon | selective-logic=all | position=before_char"),
            ("Logic off", "+ Logic off: key match: moon | secondary-filter=off | position=before_char"),
            ("Logic bool", "+ Logic bool: key match: moon | selective-logic=any | position=before_char"),
        ],
    }
    for words, expected in probes.items():
        result = await runtime.handle_command(
            RPCommand("lore", ["test", *words], "/rp lore test " + " ".join(words)), event,
        )
        lines = result.splitlines()
        actual = sorted(
            (line[4:].split(":", 1)[0], line.strip())
            for line in lines
            if line.startswith("  + ") or line.startswith("  - ")
        )
        assert actual == sorted((title, line) for title, line in expected)
        assert len(actual) == 6
        assert len({title for title, _line in actual}) == 6

    inspected = await runtime.handle_command(
        RPCommand("lore", ["inspect", "Native Atlas", "20"], "/rp lore inspect Native Atlas 20"), event,
    )
    debugged = await runtime.handle_command(
        RPCommand("lore", ["debug"], "/rp lore debug"), event,
    )
    for label, logic in (
        ("Logic any", "any"),
        ("Logic not all", "not-all"),
        ("Logic not any", "not-any"),
        ("Logic all", "all"),
        ("Logic bool", "any"),
    ):
        assert f"{label} [enabled, secondary=2, selective-logic={logic}]:" in inspected
        assert (
            f"  - {label}: enabled, keys=['moon'], secondary=2, selective-logic={logic}, "
            "secondary-keys=['night', 'sky'], order="
        ) in debugged
    assert "Logic off [enabled, secondary=2, secondary-filter=off]:" in inspected
    assert "selective-logic" not in next(
        line for line in inspected.splitlines() if line.startswith("  - Logic off")
    )
    off_debug = next(line for line in debugged.splitlines() if "Logic off:" in line)
    assert "secondary-filter=off" in off_debug
    assert "selective-logic" not in off_debug
    bool_lines = [line for line in inspected.splitlines() + debugged.splitlines() if "Logic bool" in line]
    assert bool_lines
    assert all("selective-logic=any" in line for line in bool_lines)
    assert all("not-all" not in line and "not-any" not in line for line in bool_lines)

    book = fresh.get_lorebook("Native Atlas")
    assert book is not None
    assert _canonical_json(json.loads(book["raw_json"])) == _canonical_json(snapshot)
    stored = fresh.list_lorebook_entries(book["id"])
    assert len(stored) == 6
    by_title = {entry["title"]: entry for entry in stored}
    assert set(by_title) == {title for title, _flags in cases}
    for title, _flags in cases:
        row = by_title[title]
        expected = next(item for item in snapshot["entries"].values() if item["comment"] == title)
        assert row["enabled"] == 1
        assert _canonical_json(json.loads(row["raw_json"])) == _canonical_json(expected)

    book_only = deepcopy(snapshot)
    book_only["extensions"]["true_control"] = 1
    assert _canonical_json(book_only) != _canonical_json(snapshot)
    row_only = deepcopy(next(iter(snapshot["entries"].values())))
    row_only["enabled"] = 1
    assert _canonical_json(row_only) != _canonical_json(next(iter(snapshot["entries"].values())))


@pytest.mark.asyncio
async def test_lore_runtime_native_reimport_locks_late_exclusion_diagnostics(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes_home"))
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    filler = "x" * 4804
    raw_payload = {
        "name": "Native Late Exclusion",
        "entries": {
            "0": {
                "uid": 0,
                "comment": "Chance",
                "content": "Hit",
                "key": ["moon"],
                "keysecondary": ["night", "sky"],
                "enabled": True,
                "useProbability": True,
                "probability": 50,
                "priority": 1,
                "selectiveLogic": 3,
            },
            "1": {
                "uid": 1,
                "comment": "Budget",
                "content": filler,
                "key": ["moon"],
                "keysecondary": ["night", "sky"],
                "enabled": True,
                "priority": -1,
                "selectiveLogic": 3,
            },
            "2": {
                "uid": 2,
                "comment": "Budget Off",
                "content": filler,
                "key": ["moon"],
                "keysecondary": ["night", "sky"],
                "enabled": True,
                "priority": -2,
                "selective": False,
                "selectiveLogic": 3,
            },
        },
    }
    snapshot = json.loads(json.dumps(raw_payload, ensure_ascii=False, sort_keys=True, allow_nan=False))
    export_bytes = json.dumps(
        snapshot, ensure_ascii=False, indent=2, allow_nan=False,
    ).encode("utf-8")
    store = TavernStore(tmp_path / "native-late.sqlite3")
    store.start_session(session_key)
    lorebook_id = store.save_lorebook(
        ImportedLorebook(
            name="Native Late Exclusion",
            source="native-json",
            raw=raw_payload,
            entries=tuple(
                ImportedLorebookEntry(
                    id=str(uid),
                    title=entry["comment"],
                    content=entry["content"],
                    keys=("moon",),
                    secondary_keys=("night", "sky"),
                    priority=entry["priority"],
                    probability=0.5 if entry["comment"] == "Chance" else 1.0,
                    raw=entry,
                )
                for uid, entry in enumerate(raw_payload["entries"].values())
            ),
            id="native-late-exclusion",
        )
    )
    lorebook_before = deepcopy(store.get_lorebook(lorebook_id))
    entries_before = deepcopy(store.list_lorebook_entries(lorebook_id))

    exported = await TavernRuntime(store).handle_command(
        RPCommand("lore", ["export", lorebook_id], f"/rp lore export {lorebook_id}"), Event(),
    )
    export_path = _extract_export_path(exported)
    assert export_path.read_bytes() == export_bytes
    assert snapshot == raw_payload
    assert deepcopy(store.get_lorebook(lorebook_id)) == lorebook_before
    assert deepcopy(store.list_lorebook_entries(lorebook_id)) == entries_before

    fresh = TavernStore(tmp_path / "reimport-native-late.sqlite3")
    fresh.start_session(session_key)
    runtime = TavernRuntime(fresh)
    event = Event()
    imported = await runtime.handle_command(
        RPCommand("lore", ["import", str(export_path)], "/rp lore import"), event,
    )
    bound = await runtime.handle_command(
        RPCommand("lore", ["use", "Native Late Exclusion"], "/rp lore use Native Late Exclusion"), event,
    )
    assert "Imported ST lorebook: Native Late Exclusion" in imported
    assert "lorebook bound" in bound

    def always_miss(_self):
        return 1.0

    monkeypatch.setattr(random.Random, "random", always_miss)
    tested = await runtime.handle_command(
        RPCommand("lore", ["test", "moon", "night", "sky"], "/rp lore test moon night sky"), event,
    )
    lines = tested.splitlines()
    assert "  - Chance: probability miss (0.5) | selective-logic=all | position=before_char" in lines
    assert "  - Budget: token budget exceeded | selective-logic=all | position=before_char" in lines
    assert "  - Budget Off: token budget exceeded | secondary-filter=off | position=before_char" in lines
    off_line = next(line for line in lines if "Budget Off:" in line)
    assert "selective-logic" not in off_line


@pytest.mark.asyncio
async def test_lore_runtime_export_preserves_existing_file_when_replace_fails(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    store = TavernStore(tmp_path / "tavern.sqlite3")
    lorebook_id = store.save_lorebook(import_st_lorebook_json({"name": "Atlas", "entries": []}))
    runtime = TavernRuntime(store)
    command = RPCommand("lore", ["export", lorebook_id], f"/rp lore export {lorebook_id}")
    event = Event()
    path = _extract_export_path(await runtime.handle_command(command, event))
    prior_bytes = b'{"name": "Previous Atlas", "entries": []}\n'
    path.write_bytes(prior_bytes)

    original_replace = Path.replace

    def fail_export_replace(source, target):
        if Path(target) == path:
            assert source.parent == path.parent
            assert source != path
            assert source.is_file()
            raise OSError("simulated export replace failure")
        return original_replace(source, target)

    monkeypatch.setattr(Path, "replace", fail_export_replace)

    response = await runtime.handle_command(command, event)

    assert response == "[Hermes Tavern: internal error]"
    assert path.read_bytes() == prior_bytes
    assert list(path.parent.iterdir()) == [path]


@pytest.mark.asyncio
@pytest.mark.parametrize("nonfinite", [float("nan"), float("inf"), float("-inf")])
async def test_lore_runtime_export_falls_back_for_nonfinite_raw_json(tmp_path, monkeypatch, nonfinite):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    store = TavernStore(tmp_path / "tavern.sqlite3")
    runtime = TavernRuntime(store)
    lorebook_id = store.save_lorebook(
        ImportedLorebook(
            name="Moon Atlas",
            source="test",
            raw={"name": "Raw Atlas", "extension": {"layout": [{"weight": nonfinite}]}},
            entries=(
                ImportedLorebookEntry(
                    id="persisted-moon", title="Moon", content="月亮的传说。", keys=("moon",)
                ),
            ),
        )
    )

    response = await runtime.handle_command(
        RPCommand("lore", ["export", lorebook_id], f"/rp lore export {lorebook_id}"), Event()
    )

    def reject_constant(value):
        raise ValueError(f"Nonfinite JSON constant: {value}")

    payload = json.loads(
        _extract_export_path(response).read_text(encoding="utf-8"), parse_constant=reject_constant,
    )
    assert payload["name"] == "Moon Atlas"
    assert [(entry["id"], entry["content"]) for entry in payload["entries"]] == [
        ("persisted-moon", "月亮的传说。"),
    ]


@pytest.mark.asyncio
async def test_lore_runtime_export_falls_back_for_deeply_nested_raw_json(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    store = TavernStore(tmp_path / "tavern.sqlite3")
    runtime = TavernRuntime(store)
    lorebook_id = store.save_lorebook(
        ImportedLorebook(
            name="Moon Atlas",
            source="test",
            raw={"name": "Raw Atlas"},
            entries=(
                ImportedLorebookEntry(
                    id="moon", title="Moon", content="Moon lore.", keys=("moon",)
                ),
            ),
        )
    )
    depth = sys.getrecursionlimit() + 100
    nested_raw = '{"extension":' + "[" * depth + "null" + "]" * depth + "}"
    with store.connect() as conn:
        conn.execute("UPDATE lorebooks SET raw_json = ? WHERE id = ?", (nested_raw, lorebook_id))

    response = await runtime.handle_command(
        RPCommand("lore", ["export", lorebook_id], f"/rp lore export {lorebook_id}"), Event()
    )
    assert response.startswith("Lorebook exported as JSON.\n"), response
    payload = json.loads(_extract_export_path(response).read_text(encoding="utf-8"))
    assert payload["name"] == "Moon Atlas"
    assert [(entry["title"], entry["content"]) for entry in payload["entries"]] == [
        ("Moon", "Moon lore."),
    ]
    assert store.get_lorebook(lorebook_id)["raw_json"] == nested_raw


@pytest.mark.asyncio
async def test_lore_runtime_export_falls_back_for_unpaired_surrogate_in_raw_json(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    store = TavernStore(tmp_path / "tavern.sqlite3")
    lorebook_id = store.save_lorebook(
        ImportedLorebook(
            name="Moon Atlas",
            source="test",
            raw={"name": "Raw Atlas"},
            entries=(
                ImportedLorebookEntry(
                    id="persisted-moon", title="Moon", content="月亮的传说。", keys=("moon",)
                ),
            ),
        )
    )
    raw_json = r'{"name":"Raw Atlas","extension":{"label":"\ud800"}}'
    with store.connect() as conn:
        conn.execute("UPDATE lorebooks SET raw_json = ? WHERE id = ?", (raw_json, lorebook_id))

    response = await TavernRuntime(store).handle_command(
        RPCommand("lore", ["export", lorebook_id], f"/rp lore export {lorebook_id}"), Event()
    )

    assert response.startswith("Lorebook exported as JSON.\n"), response
    payload = json.loads(_extract_export_path(response).read_bytes().decode("utf-8"))
    assert payload["name"] == "Moon Atlas"
    assert [(entry["id"], entry["content"], entry["keys"]) for entry in payload["entries"]] == [
        ("persisted-moon", "月亮的传说。", ["moon"]),
    ]
    assert store.get_lorebook(lorebook_id)["raw_json"] == raw_json


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("use_probability", "percent", "expected_probability"),
    [
        (True, 0, 0.0), (True, 0.5, 0.005), (True, 1, 0.01), (True, 2, 0.02),
        (True, 25, 0.25), (True, 100, 1.0), (False, 0, 1.0), (False, 25, 1.0),
    ],
)
async def test_lore_runtime_world_info_probability_round_trip(
    tmp_path, monkeypatch, use_probability, percent, expected_probability,
):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    payload = {
        "name": "Moon Atlas",
        "entries": {
            "0": {
                "uid": 0,
                "key": ["moon"],
                "comment": "月の記録",
                "content": "A map of the moon.",
                "useProbability": use_probability,
                "probability": percent,
            },
        },
    }
    path = tmp_path / "world-info.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    event = Event()
    store = TavernStore(tmp_path / "first.sqlite3")
    runtime = TavernRuntime(store)
    imported = await runtime.handle_command(RPCommand("lore", ["import", str(path)], "/rp lore import"), event)
    assert "Imported ST lorebook: Moon Atlas" in imported

    exported = await runtime.handle_command(RPCommand("lore", ["export", "last"], "/rp lore export last"), event)
    export_path = _extract_export_path(exported)
    assert json.loads(export_path.read_text(encoding="utf-8")) == payload

    reread_store = TavernStore(tmp_path / "reread.sqlite3")
    reread_runtime = TavernRuntime(reread_store)
    reimported = await reread_runtime.handle_command(
        RPCommand("lore", ["import", str(export_path)], "/rp lore import"), event,
    )
    assert "Imported ST lorebook: Moon Atlas" in reimported

    for candidate in (store, reread_store):
        book = candidate.get_lorebook("last")
        assert book is not None
        rows = candidate.list_lorebook_entries(book["id"])
        assert [row["probability"] for row in rows] == pytest.approx([expected_probability])
        matches = match_lorebook_entries(rows, "moon", rng=random.Random(0))
        assert [match.title for match in matches.matches] == (["月の記録"] if expected_probability == 1.0 else [])


@pytest.mark.parametrize(
    ("raw_json", "should_match"),
    [('{"useProbability":false}', True), ('{"useProbability":true}', False),
     ('{"useProbability":0}', False), ("invalid", False), ("[]", False), (None, False)],
)
def test_stored_probability_uses_original_world_info_switch(raw_json, should_match):
    row = {"title": "Atlas", "keys": ["moon"], "content": "Moon lore.",
           "probability": 0, "raw_json": raw_json}
    assert bool(match_lorebook_entries([row], "moon").matches) is should_match
    assert not match_lorebook_entries([row], "sun").matches


@pytest.mark.parametrize(
    ("fields", "expected_probability"),
    [({"probability": 1.0}, 1.0), ({"probability": 0.5}, 0.5), ({"chance": 1, "useProbability": True}, 1.0)],
)
def test_lorebook_import_preserves_legacy_probability(fields, expected_probability):
    book = import_st_lorebook_json({"entries": [{"content": "Moon lore.", **fields}]})
    assert book.entries[0].probability == expected_probability


@pytest.mark.asyncio
async def test_lore_runtime_export_fallback_payload_last_and_no_mutation(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes_home"))
    store = TavernStore(tmp_path / "tavern.sqlite3")
    runtime = TavernRuntime(store)
    event = Event()
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store.start_session(session_key)
    session_before = _parse_session_from_runtime(runtime, session_key)

    lorebook = ImportedLorebook(
        name="FallbackBook",
        source="fallback-source",
        raw=["legacy", "json", "list"],
        entries=(
            ImportedLorebookEntry(
                id="..//escape/me",
                title="FallbackEntry",
                content="Fallback content",
                keys=("moon", "star"),
                secondary_keys=("alt",),
                enabled=False,
                constant=True,
                regex=True,
                position="before_char",
                insertion_order=7,
                priority=3,
                probability=0.42,
                raw={"legacy": True},
            ),
        ),
        id="../evil/lorebook",
    )
    lorebook_id = store.save_lorebook(lorebook)
    store.append_message(store.get_active_session(session_key)["id"], "user", "hello")

    messages_before = deepcopy(store.get_messages_page(store.get_active_session(session_key)["id"], 200, 0))
    lorebooks_before = deepcopy(store.list_lorebooks())
    entries_before = deepcopy(store.list_lorebook_entries(lorebook_id))
    lorebook_before = deepcopy(store.get_lorebook(lorebook_id))

    response = await runtime.handle_command(RPCommand("lore", ["export", lorebook_id], f"/rp lore export {lorebook_id}"), event)
    path = _extract_export_path(response)
    data = json.loads(path.read_text(encoding="utf-8"))
    session_after = _parse_session_from_runtime(runtime, session_key)
    messages_after = deepcopy(store.get_messages_page(store.get_active_session(session_key)["id"], 200, 0))
    lorebooks_after = deepcopy(store.list_lorebooks())
    entries_after = deepcopy(store.list_lorebook_entries(lorebook_id))
    lorebook_after = deepcopy(store.get_lorebook(lorebook_id))

    assert data["name"] == "FallbackBook"
    assert data["source"] == "fallback-source"
    assert len(data["entries"]) == 1
    assert data["entries"][0]["title"] == "FallbackEntry"
    assert data["entries"][0]["content"] == "Fallback content"
    assert data["entries"][0]["keys"] == ["moon", "star"]
    assert data["entries"][0]["secondary_keys"] == ["alt"]
    assert data["entries"][0]["enabled"] is False
    assert data["entries"][0]["constant"] is True
    assert data["entries"][0]["regex"] is True
    assert data["entries"][0]["position"] == "before_char"
    assert data["entries"][0]["insertion_order"] == 7
    assert data["entries"][0]["priority"] == 3
    assert data["entries"][0]["probability"] == 0.42

    assert session_before == session_after
    assert messages_before == messages_after
    assert lorebooks_before == lorebooks_after
    assert entries_before == entries_after
    assert lorebook_before == lorebook_after


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("stored_primary", "stored_secondary"),
    [
        pytest.param(" moon ", "night, sky", id="literal"),
        pytest.param(json.dumps(" moon "), json.dumps("night, sky"), id="json-string"),
        pytest.param(
            json.dumps(json.dumps([" moon "])),
            json.dumps(json.dumps(["night, sky"])),
            id="double-encoded-array",
        ),
    ],
)
async def test_lore_runtime_fallback_round_trips_legacy_literal_keys(
    tmp_path, monkeypatch, stored_primary, stored_secondary,
):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes_home"))
    store = TavernStore(tmp_path / "tavern.sqlite3")
    runtime = TavernRuntime(store)
    event = Event()
    lorebook_id = store.save_lorebook(ImportedLorebook(
        name="Legacy Keys",
        source="legacy",
        raw=["legacy"],
        entries=(ImportedLorebookEntry(
            id="entry-1",
            title="Moon Atlas",
            content="Moon lore.",
        ),),
    ))
    primary = " moon "
    secondary = "night, sky"
    with store.connect() as conn:
        conn.execute(
            "UPDATE lorebook_entries SET keys_json = ?, secondary_keys_json = ? WHERE lorebook_id = ?",
            (stored_primary, stored_secondary, lorebook_id),
        )

    stored_entries = store.list_lorebook_entries(lorebook_id)
    assert [m.title for m in match_lorebook_entries(stored_entries, "the moon over the night, sky").matches] == [
        "Moon Atlas",
    ]
    assert not match_lorebook_entries(stored_entries, "the moon over the night").matches

    response = await runtime.handle_command(
        RPCommand("lore", ["export", lorebook_id], f"/rp lore export {lorebook_id}"), event,
    )
    path = _extract_export_path(response)
    entry = json.loads(path.read_text(encoding="utf-8"))["entries"][0]
    assert entry["keys"] == [primary]
    assert entry["secondary_keys"] == [secondary]

    reread_store = TavernStore(tmp_path / "reread.sqlite3")
    imported = await TavernRuntime(reread_store).handle_command(
        RPCommand("lore", ["import", str(path)], "/rp lore import"), event,
    )
    assert "Imported ST lorebook: Legacy Keys" in imported
    reread_book = reread_store.get_lorebook("last")
    assert reread_book is not None
    reread_entries = reread_store.list_lorebook_entries(reread_book["id"])
    assert [m.title for m in match_lorebook_entries(reread_entries, "the moon over the night, sky").matches] == [
        "Moon Atlas",
    ]
    assert not match_lorebook_entries(reread_entries, "the moon over the night").matches


@pytest.mark.asyncio
async def test_lore_runtime_fallback_round_trips_source_entry_ids(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes_home"))
    store = TavernStore(tmp_path / "original.sqlite3")
    lorebook = import_st_lorebook_json({
        "name": "Gate Atlas",
        "entries": [
            {"id": 0, "content": "Start here.", "insertion_order": 1, "priority": 1},
            {
                "id": "arc:gate",
                "content": "The gate opens at dawn.",
                "insertion_order": 4,
                "priority": 7,
            },
        ],
    })
    lorebook_id = store.save_lorebook(lorebook)
    with store.connect() as conn:
        conn.execute("UPDATE lorebooks SET raw_json = ? WHERE id = ?", ("null", lorebook_id))

    exported = await TavernRuntime(store).handle_command(
        RPCommand("lore", ["export", lorebook_id], f"/rp lore export {lorebook_id}"), Event(),
    )
    export_path = _extract_export_path(exported)
    entries = json.loads(export_path.read_text(encoding="utf-8"))["entries"]
    expected = [("arc:gate", "The gate opens at dawn."), ("0", "Start here.")]
    assert [(entry.get("id"), entry["content"]) for entry in entries] == expected

    reread_store = TavernStore(tmp_path / "reread.sqlite3")
    imported = await TavernRuntime(reread_store).handle_command(
        RPCommand("lore", ["import", str(export_path)], "/rp lore import"), Event(),
    )
    assert "Imported ST lorebook: Gate Atlas" in imported
    reread_id = reread_store.get_lorebook("last")["id"]
    assert [(row["id"], row["content"]) for row in reread_store.list_lorebook_entries(reread_id)] == [
        (f"{reread_id}:{entry_id}", content) for entry_id, content in expected
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("stored", "expected"),
    [
        ((float("inf"), 7, "Infinity"), (0, 7, 1.0)),
        ((1e20, -1e20, 0.25), (0, 0, 0.25)),
        ((str(2**63), str(-(2**63) - 1), 1e20), (0, 0, 1e20)),
        ((-(2**63), 2**63 - 1, 0.0), (-(2**63), 2**63 - 1, 0.0)),
        ((1.9, -1.9, 0.5), (1, -1, 0.5)),
    ],
)
async def test_lore_runtime_export_fallback_defaults_nonfinite_and_overflow_numbers(
    tmp_path, monkeypatch, stored, expected,
):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes_home"))
    store = TavernStore(tmp_path / "tavern.sqlite3")
    runtime = TavernRuntime(store)
    lorebook = ImportedLorebook(
        name="LegacyNumbers",
        source="legacy",
        raw=["legacy"],
        entries=(
            ImportedLorebookEntry(
                id="entry-1",
                title="Legacy entry",
                content="Legacy content",
                keys=("legacy",),
                insertion_order=3,
                priority=7,
                probability=0.5,
            ),
        ),
        id="legacy-numbers",
    )
    lorebook_id = store.save_lorebook(lorebook)
    with store.connect() as conn:
        conn.execute(
            "UPDATE lorebook_entries SET insertion_order = ?, priority = ?, probability = ? WHERE lorebook_id = ?",
            (*stored, lorebook_id),
        )

    response = await runtime.handle_command(
        RPCommand("lore", ["export", lorebook_id], f"/rp lore export {lorebook_id}"),
        Event(),
    )
    data = json.loads(_extract_export_path(response).read_text(encoding="utf-8"))

    entry = data["entries"][0]
    assert (entry["insertion_order"], entry["priority"], entry["probability"]) == expected


@pytest.mark.asyncio
async def test_lore_runtime_export_uses_last_reference(monkeypatch, tmp_path):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes_home"))
    store = TavernStore(tmp_path / "tavern.sqlite3")
    runtime = TavernRuntime(store)
    raw_one = {"name": "First", "entries": [{"comment": "One", "content": "One content", "keys": ["one"]}]}
    raw_two = {"name": "Second", "entries": [{"comment": "Two", "content": "Two content", "keys": ["two"]}]}
    store.save_lorebook(ImportedLorebook(name="First", source="test", raw=raw_one, entries=(ImportedLorebookEntry(id="1", title="First", content="One", keys=("one",)),)))
    store.save_lorebook(ImportedLorebook(name="Second", source="test", raw=raw_two, entries=(ImportedLorebookEntry(id="2", title="Second", content="Two", keys=("two",)),)))
    response = await runtime.handle_command(RPCommand("lore", ["export", "last"], "/rp lore export last"), Event())
    path = _extract_export_path(response)
    data = json.loads(path.read_text(encoding="utf-8"))

    assert data["name"] == "Second"


@pytest.mark.asyncio
async def test_lore_runtime_export_path_is_within_lorebook_exports_directory(monkeypatch, tmp_path):
    home = tmp_path / "home with escape"
    monkeypatch.setenv("HERMES_HOME", str(home))
    store = TavernStore(tmp_path / "tavern.sqlite3")
    runtime = TavernRuntime(store)

    lorebook = ImportedLorebook(
        name="Path",
        source="test",
        raw=["legacy"],
        entries=(ImportedLorebookEntry(id="1", title="Path", content="Path", keys=("path",)),),
        id="../../../../outside",
    )
    lorebook_id = store.save_lorebook(lorebook)
    response = await runtime.handle_command(RPCommand("lore", ["export", lorebook_id], f"/rp lore export {lorebook_id}"), Event())
    path = _extract_export_path(response)

    export_dir = get_hermes_home() / "plugins" / "hermes-tavern" / "exports" / "lorebooks"
    assert path.exists()
    assert path.parent == export_dir
    assert path.resolve().is_relative_to(export_dir.resolve())


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("raw_title", "expected_display_title"),
    [
        pytest.param("Moon", "Moon", id="ordinary"),
        pytest.param("Moon\r\n\tNorth", "Moon North", id="multiline"),
        pytest.param("\u2003Moon\u00a0\n\u2009North\tStar\u202f", "Moon North Star", id="unicode-whitespace"),
        pytest.param("Moon " + "N" * 170, "Moon " + "N" * 170, id="long"),
        pytest.param("  \r\n\t\u2003 ", "untitled", id="whitespace-only"),
    ],
)
async def test_lore_modules_appear_in_debug_prompt(tmp_path, raw_title, expected_display_title):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar"}))
    lorebook_id = store.save_lorebook(
        ImportedLorebook(
            name="Atlas",
            source="test",
            raw={"name": "Atlas"},
            entries=(
                ImportedLorebookEntry(
                    id="moon",
                    title=raw_title,
                    content="The moon is cracked.",
                    keys=("moon",),
                ),
            ),
        )
    )
    runtime = TavernRuntime(store)
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    store.set_session_lorebook(session_key, lorebook_id)
    active = store.get_active_session(session_key)
    store.append_message(active["id"], "user", "Tell me about the moon")

    prompt = await runtime.handle_command(RPCommand("debug", ["prompt"], "/rp debug prompt"), Event())
    context = await runtime.handle_command(RPCommand("debug", ["context"], "/rp debug context"), Event())

    expected_prompt_row = f"  [module 1] system/lore:{expected_display_title}: The moon is cracked."
    expected_context_row = f"  [module 1] system/lore:{expected_display_title} tokens=5: The moon is cracked."

    for report in (prompt, context):
        assert "\r" not in report
        assert "\t" not in report

    prompt_lines = prompt.splitlines()
    context_lines = context.splitlines()

    assert f"lorebook: {lorebook_id}" in prompt_lines
    assert "showing rows 1-6 of 6 (page 1/1)" in prompt_lines
    assert "  [module 0] system/char_system: Scholar" in prompt_lines
    assert expected_prompt_row in prompt_lines

    assert "showing rows 1-6 of 6 (page 1/1)" in context_lines
    assert "  [module 0] system/char_system tokens=1: Scholar" in context_lines
    assert expected_context_row in context_lines

    stored_entries = store.list_lorebook_entries(lorebook_id)
    assert len(stored_entries) == 1
    assert stored_entries[0]["title"] == raw_title
    matched = match_lorebook_entries(stored_entries, "Tell me about the moon")
    assert len(matched.matches) == 1
    assert matched.matches[0].module is not None
    assert matched.matches[0].module.name == f"lore:{raw_title}"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("moon_title", "expected_moon_title", "sun_title", "expected_sun_title"),
    [
        pytest.param("Moon", "Moon", "Sun", "Sun", id="ordinary"),
        pytest.param(
            "Moon\r\n\tTrail\u2028North",
            "Moon Trail North",
            "Sun\r\n\tBay\u2028South",
            "Sun Bay South",
            id="multiline",
        ),
        pytest.param(
            "  \r\n\t\u2028 ",
            "untitled",
            " \n\t\u2028 ",
            "untitled",
            id="whitespace-only",
        ),
        pytest.param(
            "Moon " + "Orbit " * 22 + "Watch",
            "Moon " + "Orbit " * 22 + "Watch",
            "Sun " + "Flare " * 22 + "Watch",
            "Sun " + "Flare " * 22 + "Watch",
            id="long",
        ),
    ],
)
async def test_lore_enable_disable_entry_affects_matching(
    tmp_path, moon_title, expected_moon_title, sun_title, expected_sun_title
):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.start_session("telegram:chat:chat-1:thread:main:user:user-1")
    lorebook_id = store.save_lorebook(
        ImportedLorebook(
            name="Atlas",
            source="test",
            raw={"name": "Atlas"},
            entries=(
                ImportedLorebookEntry(
                    id="moon",
                    title=moon_title,
                    content="The moon is cracked.",
                    keys=("moon",),
                    enabled=True,
                ),
                ImportedLorebookEntry(
                    id="sun",
                    title=sun_title,
                    content="The sun is blue.",
                    keys=("sun",),
                    enabled=False,
                ),
            ),
            id="atlas",
        )
    )
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("lore", ["use", "Atlas"], "/rp lore use Atlas"), Event())

    stored_entries = {row["id"]: row for row in store.list_lorebook_entries(lorebook_id)}
    moon_id = f"{lorebook_id}:moon"
    sun_id = f"{lorebook_id}:sun"
    moon_ref = "Moon" if moon_title == "Moon" else stored_entries[moon_id]["id"]
    sun_ref = "Sun" if sun_title == "Sun" else stored_entries[sun_id]["id"]

    before = await runtime.handle_command(RPCommand("lore", ["test", "moon", "sun"], "/rp lore test moon sun"), Event())
    disabled = await runtime.handle_command(
        RPCommand("lore", ["disable", moon_ref], f"/rp lore disable {moon_ref}"), Event()
    )
    after_disable = await runtime.handle_command(RPCommand("lore", ["test", "moon", "sun"], "/rp lore test moon sun"), Event())
    enabled = await runtime.handle_command(
        RPCommand("lore", ["enable", sun_ref], f"/rp lore enable {sun_ref}"), Event()
    )
    after_enable = await runtime.handle_command(RPCommand("lore", ["test", "moon", "sun"], "/rp lore test moon sun"), Event())

    assert f"+ {expected_moon_title}: key match: moon" in before
    assert f"+ {expected_sun_title}: key match: sun" not in before
    assert disabled.splitlines() == [f"Hermes Tavern lore entry disabled: {expected_moon_title}"]
    assert "\t" not in disabled
    assert f"+ {expected_moon_title}: key match: moon" not in after_disable
    assert enabled.splitlines() == [f"Hermes Tavern lore entry enabled: {expected_sun_title}"]
    assert "\t" not in enabled
    assert f"+ {expected_sun_title}: key match: sun" in after_enable

    stored_after = {row["id"]: row for row in store.list_lorebook_entries(lorebook_id)}
    assert stored_after[moon_id]["title"] == moon_title
    assert stored_after[sun_id]["title"] == sun_title


@pytest.mark.asyncio
async def test_lore_runtime_fallback_round_trips_legacy_flags(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes_home"))
    store = TavernStore(tmp_path / "legacy.sqlite3")
    runtime = TavernRuntime(store)
    lorebook = ImportedLorebook(
        name="LegacyFlags",
        source="test",
        raw=["legacy"],
        entries=(
            ImportedLorebookEntry(id="moon", title="Moon", content="Moon lore.", keys=("mo+n",)),
            ImportedLorebookEntry(id="sun", title="Sun", content="Sun lore.", keys=("sun",), priority=2),
            ImportedLorebookEntry(id="star", title="Star", content="Star lore.", keys=("star",), priority=1),
        ),
    )
    lorebook_id = store.save_lorebook(lorebook)
    flags = ("enabled", "constant", "regex")
    moon_flags = ("  YeS  ", "  OfF  ", "  yEs\n")
    sun_flags = ("  OfF  ", "  TrUe  ", "  No  ")
    star_flags = ("\tOn  ", " YeS\t", "  fAlSe ")
    with store.connect() as conn:
        conn.executemany(
            "UPDATE lorebook_entries SET enabled = ?, constant = ?, regex = ? WHERE id = ?",
            [
                (*moon_flags, f"{lorebook_id}:moon"),
                (*sun_flags, f"{lorebook_id}:sun"),
                (*star_flags, f"{lorebook_id}:star"),
            ],
        )

    rows = store.list_lorebook_entries(lorebook_id)
    assert [(row["title"], *(row[flag] for flag in flags)) for row in rows] == [
        ("Sun", *sun_flags),
        ("Star", *star_flags),
        ("Moon", *moon_flags),
    ]
    expected_matches = [("Star", "constant"), ("Moon", "key match: mo+n")]
    matches = match_lorebook_entries(rows, "mooon sun").matches
    assert [(match.title, match.reason) for match in matches] == expected_matches

    exported = await runtime.handle_command(
        RPCommand("lore", ["export", lorebook_id], f"/rp lore export {lorebook_id}"), Event(),
    )
    export_path = _extract_export_path(exported)
    entries = json.loads(export_path.read_text(encoding="utf-8"))["entries"]
    assert [(entry["title"], *(entry[flag] for flag in flags)) for entry in entries] == [
        ("Sun", False, True, False),
        ("Star", True, True, False),
        ("Moon", True, False, True),
    ]
    assert all(isinstance(entry[flag], bool) for entry in entries for flag in flags)

    reread_store = TavernStore(tmp_path / "reread.sqlite3")
    imported = await TavernRuntime(reread_store).handle_command(
        RPCommand("lore", ["import", str(export_path)], "/rp lore import"), Event(),
    )
    assert "Imported ST lorebook: LegacyFlags" in imported
    reread_rows = reread_store.list_lorebook_entries(reread_store.get_lorebook("last")["id"])
    assert [(row["title"], *(row[flag] for flag in flags)) for row in reread_rows] == [
        ("Sun", 0, 1, 0),
        ("Star", 1, 1, 0),
        ("Moon", 1, 0, 1),
    ]
    reread_matches = match_lorebook_entries(reread_rows, "mooon sun").matches
    assert [(match.title, match.reason) for match in reread_matches] == expected_matches


@pytest.mark.asyncio
async def test_lore_runtime_fallback_round_trips_selective_filter(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes_home"))
    store = TavernStore(tmp_path / "selective.sqlite3")
    lorebook_id = store.save_lorebook(ImportedLorebook(
        name="Selective Filters",
        source="test",
        raw=["legacy"],
        entries=tuple(
            ImportedLorebookEntry(
                id=str(index), title=title, content=f"{title} lore.",
                keys=("moon",), secondary_keys=("night",), raw=raw,
            )
            for index, (title, raw) in enumerate([
                ("Disabled", {"selective": False}),
                ("Active", {"selective": True}),
                ("Default", {}),
                ("String false", {"selective": "false"}),
            ])
        ),
    ))

    rows = store.list_lorebook_entries(lorebook_id)
    assert [match.title for match in match_lorebook_entries(rows, "moon").matches] == ["Disabled"]
    exported = await TavernRuntime(store).handle_command(
        RPCommand("lore", ["export", lorebook_id], f"/rp lore export {lorebook_id}"), Event(),
    )
    export_path = _extract_export_path(exported)
    reread_store = TavernStore(tmp_path / "reread.sqlite3")
    imported = await TavernRuntime(reread_store).handle_command(
        RPCommand("lore", ["import", str(export_path)], "/rp lore import"), Event(),
    )
    assert "Imported ST lorebook: Selective Filters" in imported
    reread_rows = reread_store.list_lorebook_entries(reread_store.get_lorebook("last")["id"])
    assert [match.title for match in match_lorebook_entries(reread_rows, "moon").matches] == ["Disabled"]
    assert {match.title for match in match_lorebook_entries(reread_rows, "moon night").matches} == {
        "Disabled", "Active", "Default", "String false",
    }
    entries = json.loads(export_path.read_text(encoding="utf-8"))["entries"]
    assert {entry["title"]: entry["selective"] for entry in entries if "selective" in entry} == {
        "Disabled": False,
    }


@pytest.mark.asyncio
async def test_lore_runtime_fallback_round_trips_selective_logic(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes_home"))
    store = TavernStore(tmp_path / "selective-logic.sqlite3")
    cases = [
        ("Logic any", {"selectiveLogic": 0}),
        ("Logic not all", {"selectiveLogic": 1}),
        ("Logic not any", {"selectiveLogic": 2}),
        ("Logic all", {"selectiveLogic": 3}),
        ("Logic off", {"selective": False, "selectiveLogic": 2}),
        ("Logic bool", {"selectiveLogic": True}),
    ]
    lorebook_id = store.save_lorebook(ImportedLorebook(
        name="Selective Logic",
        source="test",
        raw=["legacy"],
        entries=tuple(
            ImportedLorebookEntry(
                id=str(index), title=title, content=f"{title} lore.",
                keys=("moon",), secondary_keys=("night", "sky"), raw=raw,
            )
            for index, (title, raw) in enumerate(cases)
        ),
    ))

    exported = await TavernRuntime(store).handle_command(
        RPCommand("lore", ["export", lorebook_id], f"/rp lore export {lorebook_id}"), Event(),
    )
    export_path = _extract_export_path(exported)
    entries = json.loads(export_path.read_text(encoding="utf-8"))["entries"]
    by_title = {entry["title"]: entry for entry in entries}
    assert [by_title[title].get("selectiveLogic") for title, _raw in cases] == [0, 1, 2, 3, None, 0]
    assert "selectiveLogic" not in by_title["Logic off"]
    assert by_title["Logic off"]["selective"] is False

    reread_store = TavernStore(tmp_path / "reread-logic.sqlite3")
    imported = await TavernRuntime(reread_store).handle_command(
        RPCommand("lore", ["import", str(export_path)], "/rp lore import"), Event(),
    )
    assert "Imported ST lorebook: Selective Logic" in imported
    before = store.list_lorebook_entries(lorebook_id)
    after = reread_store.list_lorebook_entries(reread_store.get_lorebook("last")["id"])

    def titles(rows, text):
        return [match.title for match in match_lorebook_entries(rows, text).matches]

    for probe in ("moon", "moon night", "moon night sky"):
        assert titles(before, probe) == titles(after, probe)
    assert sorted(titles(after, "moon")) == ["Logic not all", "Logic not any", "Logic off"]
    assert sorted(titles(after, "moon night")) == [
        "Logic any", "Logic bool", "Logic not all", "Logic off",
    ]
    assert sorted(titles(after, "moon night sky")) == [
        "Logic all", "Logic any", "Logic bool", "Logic off",
    ]


@pytest.mark.asyncio
async def test_lore_runtime_fallback_reimport_locks_selective_logic_diagnostics(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes_home"))
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store = TavernStore(tmp_path / "fallback-logic.sqlite3")
    store.start_session(session_key)
    cases = [
        ("Logic any", {"selectiveLogic": 0}),
        ("Logic not all", {"selectiveLogic": 1}),
        ("Logic not any", {"selectiveLogic": 2}),
        ("Logic all", {"selectiveLogic": 3}),
        ("Logic off", {"selective": False, "selectiveLogic": 2}),
        ("Logic bool", {"selectiveLogic": True}),
    ]
    lorebook_id = store.save_lorebook(ImportedLorebook(
        name="Fallback Selective Logic",
        source="test",
        raw=["legacy"],
        entries=tuple(
            ImportedLorebookEntry(
                id=str(index), title=title, content=f"{title} lore.",
                keys=("moon",), secondary_keys=("night", "sky"), raw=raw,
            )
            for index, (title, raw) in enumerate(cases)
        ),
    ))
    session_id = store.get_active_session(session_key)["id"]
    store.append_message(session_id, "user", "moon night sky")
    lorebook_before = deepcopy(store.get_lorebook(lorebook_id))
    entries_before = deepcopy(store.list_lorebook_entries(lorebook_id))
    messages_before = deepcopy(store.get_messages_page(session_id, 200, 0))
    assert all(row["enabled"] == 1 for row in entries_before)

    exported = await TavernRuntime(store).handle_command(
        RPCommand("lore", ["export", lorebook_id], f"/rp lore export {lorebook_id}"), Event(),
    )
    export_path = _extract_export_path(exported)
    payload = json.loads(export_path.read_text(encoding="utf-8"))
    assert payload["name"] == "Fallback Selective Logic"
    assert isinstance(payload["entries"], list)
    by_title = {entry["title"]: entry for entry in payload["entries"]}
    assert [by_title[title].get("selectiveLogic") for title, _raw in cases] == [0, 1, 2, 3, None, 0]
    assert "selectiveLogic" not in by_title["Logic off"]
    assert by_title["Logic off"]["selective"] is False
    assert all(entry["enabled"] is True for entry in payload["entries"])

    assert deepcopy(store.get_lorebook(lorebook_id)) == lorebook_before
    assert deepcopy(store.list_lorebook_entries(lorebook_id)) == entries_before
    assert deepcopy(store.get_messages_page(session_id, 200, 0)) == messages_before

    fresh = TavernStore(tmp_path / "reimport-logic.sqlite3")
    fresh.start_session(session_key)
    runtime = TavernRuntime(fresh)
    event = Event()
    imported = await runtime.handle_command(
        RPCommand("lore", ["import", str(export_path)], "/rp lore import"), event,
    )
    bound = await runtime.handle_command(
        RPCommand("lore", ["use", "Fallback Selective Logic"], "/rp lore use Fallback Selective Logic"), event,
    )
    assert "Imported ST lorebook: Fallback Selective Logic" in imported
    assert "lorebook bound" in bound

    fresh = TavernStore(tmp_path / "reimport-logic.sqlite3")
    runtime = TavernRuntime(fresh)
    reimported = fresh.list_lorebook_entries(fresh.get_lorebook("Fallback Selective Logic")["id"])
    assert len(reimported) == 6
    assert all(row["enabled"] == 1 for row in reimported)

    probes = {
        ("moon",): [
            ("Logic any", "- Logic any: secondary key filter miss | selective-logic=any | position=before_char"),
            ("Logic not all", "+ Logic not all: key match: moon | selective-logic=not-all | position=before_char"),
            ("Logic not any", "+ Logic not any: key match: moon | selective-logic=not-any | position=before_char"),
            ("Logic all", "- Logic all: secondary key filter miss (all) | selective-logic=all | position=before_char"),
            ("Logic off", "+ Logic off: key match: moon | secondary-filter=off | position=before_char"),
            ("Logic bool", "- Logic bool: secondary key filter miss | selective-logic=any | position=before_char"),
        ],
        ("moon", "night"): [
            ("Logic any", "+ Logic any: key match: moon | selective-logic=any | position=before_char"),
            ("Logic not all", "+ Logic not all: key match: moon | selective-logic=not-all | position=before_char"),
            ("Logic not any", "- Logic not any: secondary key filter miss (not any) | selective-logic=not-any | position=before_char"),
            ("Logic all", "- Logic all: secondary key filter miss (all) | selective-logic=all | position=before_char"),
            ("Logic off", "+ Logic off: key match: moon | secondary-filter=off | position=before_char"),
            ("Logic bool", "+ Logic bool: key match: moon | selective-logic=any | position=before_char"),
        ],
        ("moon", "night", "sky"): [
            ("Logic any", "+ Logic any: key match: moon | selective-logic=any | position=before_char"),
            ("Logic not all", "- Logic not all: secondary key filter miss (not all) | selective-logic=not-all | position=before_char"),
            ("Logic not any", "- Logic not any: secondary key filter miss (not any) | selective-logic=not-any | position=before_char"),
            ("Logic all", "+ Logic all: key match: moon | selective-logic=all | position=before_char"),
            ("Logic off", "+ Logic off: key match: moon | secondary-filter=off | position=before_char"),
            ("Logic bool", "+ Logic bool: key match: moon | selective-logic=any | position=before_char"),
        ],
    }
    for words, expected in probes.items():
        result = await runtime.handle_command(
            RPCommand("lore", ["test", *words], "/rp lore test " + " ".join(words)), event,
        )
        lines = result.splitlines()
        actual = sorted(
            (line[4:].split(":", 1)[0], line.strip())
            for line in lines
            if line.startswith("  + ") or line.startswith("  - ")
        )
        assert actual == sorted((title, line) for title, line in expected)
        assert len(actual) == 6
        assert len({title for title, _line in actual}) == 6

    inspected = await runtime.handle_command(
        RPCommand("lore", ["inspect", "Fallback Selective Logic", "20"], "/rp lore inspect Fallback Selective Logic 20"), event,
    )
    debugged = await runtime.handle_command(
        RPCommand("lore", ["debug"], "/rp lore debug"), event,
    )
    for label, logic in (
        ("Logic any", "any"),
        ("Logic not all", "not-all"),
        ("Logic not any", "not-any"),
        ("Logic all", "all"),
        ("Logic bool", "any"),
    ):
        assert f"{label} [enabled, secondary=2, selective-logic={logic}]:" in inspected
        assert (
            f"  - {label}: enabled, keys=['moon'], secondary=2, selective-logic={logic}, "
            "secondary-keys=['night', 'sky'], order="
        ) in debugged
    assert "Logic off [enabled, secondary=2, secondary-filter=off]:" in inspected
    assert "selective-logic" not in next(
        line for line in inspected.splitlines() if line.startswith("  - Logic off")
    )
    off_debug = next(line for line in debugged.splitlines() if "Logic off:" in line)
    assert "secondary-filter=off" in off_debug
    assert "selective-logic" not in off_debug
    bool_lines = [line for line in inspected.splitlines() + debugged.splitlines() if "Logic bool" in line]
    assert bool_lines
    assert all("selective-logic=any" in line for line in bool_lines)
    assert all("not-all" not in line and "not-any" not in line for line in bool_lines)


@pytest.mark.asyncio
async def test_lore_runtime_fallback_reimport_locks_late_exclusion_diagnostics(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes_home"))
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store = TavernStore(tmp_path / "fallback-late.sqlite3")
    store.start_session(session_key)
    filler = "x" * 4804
    lorebook_id = store.save_lorebook(ImportedLorebook(
        name="Fallback Late Exclusion",
        source="test",
        raw=["legacy"],
        entries=(
            ImportedLorebookEntry(
                id="chance", title="Chance", content="Hit", keys=("moon",),
                secondary_keys=("night", "sky"), priority=1, probability=0.5,
                raw={"selectiveLogic": 3},
            ),
            ImportedLorebookEntry(
                id="budget", title="Budget", content=filler, keys=("moon",),
                secondary_keys=("night", "sky"), priority=-1,
                raw={"selectiveLogic": 3},
            ),
            ImportedLorebookEntry(
                id="budget-off", title="Budget Off", content=filler, keys=("moon",),
                secondary_keys=("night", "sky"), priority=-2,
                raw={"selective": False, "selectiveLogic": 3},
            ),
        ),
    ))
    lorebook_before = deepcopy(store.get_lorebook(lorebook_id))
    entries_before = deepcopy(store.list_lorebook_entries(lorebook_id))

    exported = await TavernRuntime(store).handle_command(
        RPCommand("lore", ["export", lorebook_id], f"/rp lore export {lorebook_id}"), Event(),
    )
    export_path = _extract_export_path(exported)
    payload = json.loads(export_path.read_text(encoding="utf-8"))
    by_title = {entry["title"]: entry for entry in payload["entries"]}
    assert by_title["Chance"]["probability"] == 0.5
    assert by_title["Chance"]["selectiveLogic"] == 3
    assert by_title["Budget"]["selectiveLogic"] == 3
    assert by_title["Budget Off"]["selective"] is False
    assert "selectiveLogic" not in by_title["Budget Off"]

    assert deepcopy(store.get_lorebook(lorebook_id)) == lorebook_before
    assert deepcopy(store.list_lorebook_entries(lorebook_id)) == entries_before

    fresh = TavernStore(tmp_path / "reimport-late.sqlite3")
    fresh.start_session(session_key)
    runtime = TavernRuntime(fresh)
    event = Event()
    imported = await runtime.handle_command(
        RPCommand("lore", ["import", str(export_path)], "/rp lore import"), event,
    )
    bound = await runtime.handle_command(
        RPCommand("lore", ["use", "Fallback Late Exclusion"], "/rp lore use Fallback Late Exclusion"), event,
    )
    assert "Imported ST lorebook: Fallback Late Exclusion" in imported
    assert "lorebook bound" in bound

    def always_miss(_self):
        return 1.0

    monkeypatch.setattr(random.Random, "random", always_miss)
    tested = await runtime.handle_command(
        RPCommand("lore", ["test", "moon", "night", "sky"], "/rp lore test moon night sky"), event,
    )
    lines = tested.splitlines()
    assert "  - Chance: probability miss (0.5) | selective-logic=all | position=before_char" in lines
    assert "  - Budget: token budget exceeded | selective-logic=all | position=before_char" in lines
    assert "  - Budget Off: token budget exceeded | secondary-filter=off | position=before_char" in lines
    off_line = next(line for line in lines if "Budget Off:" in line)
    assert "selective-logic" not in off_line


@pytest.mark.asyncio
async def test_lore_runtime_direct_bind_locks_probability_miss_when_secondary_filter_off(
    tmp_path, monkeypatch,
):
    store = TavernStore(tmp_path / "direct-probability-off.sqlite3")
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store.start_session(session_key)
    lorebook_id = store.save_lorebook(ImportedLorebook(
        name="Direct Probability Off",
        source="test",
        raw=["legacy"],
        entries=(
            ImportedLorebookEntry(
                id="chance-off", title="Chance Off", content="Hit", keys=("moon",),
                secondary_keys=("night", "sky"), probability=0.5,
                raw={"selective": False, "selectiveLogic": 3},
            ),
            ImportedLorebookEntry(
                id="chance-on", title="Chance On", content="Hit", keys=("moon",),
                secondary_keys=("night", "sky"), probability=0.5,
                raw={"selectiveLogic": 3},
            ),
        ),
    ))
    store.set_session_lorebook(session_key, lorebook_id)

    def always_miss(_self):
        return 1.0

    monkeypatch.setattr(random.Random, "random", always_miss)
    tested = await TavernRuntime(store).handle_command(
        RPCommand("lore", ["test", "moon"], "/rp lore test moon"), Event(),
    )
    lines = tested.splitlines()
    assert "  - Chance Off: probability miss (0.5) | secondary-filter=off | position=before_char" in lines
    off_line = next(line for line in lines if "Chance Off:" in line)
    assert "selective-logic" not in off_line
    assert "  - Chance On: secondary key filter miss (all) | selective-logic=all | position=before_char" in lines
    on_line = next(line for line in lines if "Chance On:" in line)
    assert "probability miss" not in on_line


@pytest.mark.asyncio
@pytest.mark.parametrize("export_kind", ["native", "fallback"])
async def test_lore_runtime_reimport_locks_probability_miss_when_secondary_filter_off(
    tmp_path, monkeypatch, export_kind,
):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes_home"))
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store = TavernStore(tmp_path / f"{export_kind}-probability-off.sqlite3")
    store.start_session(session_key)
    if export_kind == "native":
        book_name = "Native Probability Off"
        raw_payload = {
            "name": book_name,
            "entries": {
                "0": {
                    "uid": 0,
                    "comment": "Chance Off",
                    "content": "Hit",
                    "key": ["moon"],
                    "keysecondary": ["night", "sky"],
                    "enabled": True,
                    "useProbability": True,
                    "probability": 50,
                    "selective": False,
                    "selectiveLogic": 3,
                },
                "1": {
                    "uid": 1,
                    "comment": "Chance On",
                    "content": "Hit",
                    "key": ["moon"],
                    "keysecondary": ["night", "sky"],
                    "enabled": True,
                    "useProbability": True,
                    "probability": 50,
                    "selectiveLogic": 3,
                },
            },
        }
        snapshot = json.loads(json.dumps(raw_payload, ensure_ascii=False, sort_keys=True, allow_nan=False))
        export_bytes = json.dumps(
            snapshot, ensure_ascii=False, indent=2, allow_nan=False,
        ).encode("utf-8")
        lorebook_id = store.save_lorebook(
            ImportedLorebook(
                name=book_name,
                source="native-json",
                raw=raw_payload,
                entries=tuple(
                    ImportedLorebookEntry(
                        id=str(uid),
                        title=entry["comment"],
                        content=entry["content"],
                        keys=("moon",),
                        secondary_keys=("night", "sky"),
                        probability=0.5,
                        raw=entry,
                    )
                    for uid, entry in enumerate(raw_payload["entries"].values())
                ),
                id="native-probability-off",
            )
        )
    else:
        book_name = "Fallback Probability Off"
        raw_payload = None
        snapshot = None
        export_bytes = None
        lorebook_id = store.save_lorebook(ImportedLorebook(
            name=book_name,
            source="test",
            raw=["legacy"],
            entries=(
                ImportedLorebookEntry(
                    id="chance-off", title="Chance Off", content="Hit", keys=("moon",),
                    secondary_keys=("night", "sky"), probability=0.5,
                    raw={"selective": False, "selectiveLogic": 3},
                ),
                ImportedLorebookEntry(
                    id="chance-on", title="Chance On", content="Hit", keys=("moon",),
                    secondary_keys=("night", "sky"), probability=0.5,
                    raw={"selectiveLogic": 3},
                ),
            ),
        ))
    lorebook_before = deepcopy(store.get_lorebook(lorebook_id))
    entries_before = deepcopy(store.list_lorebook_entries(lorebook_id))

    exported = await TavernRuntime(store).handle_command(
        RPCommand("lore", ["export", lorebook_id], f"/rp lore export {lorebook_id}"), Event(),
    )
    export_path = _extract_export_path(exported)
    if export_kind == "native":
        assert export_path.read_bytes() == export_bytes
        assert snapshot == raw_payload
    else:
        payload = json.loads(export_path.read_text(encoding="utf-8"))
        by_title = {entry["title"]: entry for entry in payload["entries"]}
        assert by_title["Chance Off"]["selective"] is False
        assert "selectiveLogic" not in by_title["Chance Off"]
        assert by_title["Chance Off"]["probability"] == 0.5
        assert by_title["Chance On"]["probability"] == 0.5
        assert by_title["Chance On"]["selectiveLogic"] == 3
    assert deepcopy(store.get_lorebook(lorebook_id)) == lorebook_before
    assert deepcopy(store.list_lorebook_entries(lorebook_id)) == entries_before

    fresh = TavernStore(tmp_path / f"reimport-{export_kind}-probability-off.sqlite3")
    fresh.start_session(session_key)
    runtime = TavernRuntime(fresh)
    event = Event()
    imported = await runtime.handle_command(
        RPCommand("lore", ["import", str(export_path)], "/rp lore import"), event,
    )
    bound = await runtime.handle_command(
        RPCommand("lore", ["use", book_name], f"/rp lore use {book_name}"), event,
    )
    assert f"Imported ST lorebook: {book_name}" in imported
    assert "lorebook bound" in bound

    def always_miss(_self):
        return 1.0

    monkeypatch.setattr(random.Random, "random", always_miss)
    tested = await runtime.handle_command(
        RPCommand("lore", ["test", "moon"], "/rp lore test moon"), event,
    )
    lines = tested.splitlines()
    assert "  - Chance Off: probability miss (0.5) | secondary-filter=off | position=before_char" in lines
    off_line = next(line for line in lines if "Chance Off:" in line)
    assert "selective-logic" not in off_line
    assert "  - Chance On: secondary key filter miss (all) | selective-logic=all | position=before_char" in lines
    on_line = next(line for line in lines if "Chance On:" in line)
    assert "probability miss" not in on_line


@pytest.mark.asyncio
async def test_lore_runtime_import_locks_probability_miss_after_selective_match(
    tmp_path, monkeypatch,
):
    path = tmp_path / "selective-probability.json"
    path.write_text(json.dumps({
        "name": "Selective Probability",
        "entries": {
            "0": {
                "uid": 0,
                "comment": "Keep",
                "content": "The moon stays.",
                "key": ["moon"],
                "keysecondary": ["night", "sky"],
                "enabled": True,
                "selectiveLogic": 3,
                "probability": 1,
            },
            "1": {
                "uid": 1,
                "comment": "Chance",
                "content": "The moon flickers.",
                "key": ["moon"],
                "keysecondary": ["night", "sky"],
                "enabled": True,
                "useProbability": True,
                "probability": 50,
                "selectiveLogic": 3,
            },
        },
    }), encoding="utf-8")
    db_path = tmp_path / "selective-probability.sqlite3"
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store = TavernStore(db_path)
    store.start_session(session_key)
    runtime = TavernRuntime(store)
    event = Event()
    imported = await runtime.handle_command(
        RPCommand("lore", ["import", str(path)], "/rp lore import"), event,
    )
    bound = await runtime.handle_command(
        RPCommand("lore", ["use", "Selective Probability"], "/rp lore use Selective Probability"), event,
    )
    assert "Imported ST lorebook: Selective Probability" in imported
    assert "lorebook bound" in bound

    book = store.get_lorebook("Selective Probability")
    assert book is not None
    stored = {entry["title"]: entry for entry in store.list_lorebook_entries(book["id"])}
    assert json.loads(stored["Keep"]["secondary_keys_json"]) == ["night", "sky"]
    assert json.loads(stored["Chance"]["secondary_keys_json"]) == ["night", "sky"]
    assert stored["Chance"]["probability"] == 0.5
    assert json.loads(stored["Chance"]["raw_json"])["selectiveLogic"] == 3
    assert json.loads(stored["Keep"]["raw_json"])["selectiveLogic"] == 3

    draws = {"count": 0}

    def always_miss(_self):
        draws["count"] += 1
        return 1.0

    monkeypatch.setattr(random.Random, "random", always_miss)

    night_only = await runtime.handle_command(
        RPCommand("lore", ["test", "moon", "night"], "/rp lore test moon night"), event,
    )
    night_draws = draws["count"]
    draws["count"] = 0
    sky_only = await runtime.handle_command(
        RPCommand("lore", ["test", "moon", "sky"], "/rp lore test moon sky"), event,
    )
    sky_draws = draws["count"]
    draws["count"] = 0
    tested = await runtime.handle_command(
        RPCommand("lore", ["test", "moon", "night", "sky"], "/rp lore test moon night sky"), event,
    )
    full_draws = draws["count"]

    for partial in (night_only, sky_only):
        partial_lines = partial.splitlines()
        assert "Lorebook test: 0 matched, 2 excluded" in partial_lines[0]
        assert (
            "  - Keep: secondary key filter miss (all) | selective-logic=all | position=before_char"
            in partial_lines
        )
        assert (
            "  - Chance: secondary key filter miss (all) | selective-logic=all | position=before_char"
            in partial_lines
        )
    assert night_draws == 0
    assert sky_draws == 0

    lines = tested.splitlines()
    assert "Lorebook test: 1 matched, 1 excluded" in lines[0]
    assert "  + Keep: key match: moon | selective-logic=all | position=before_char" in lines
    assert (
        "  - Chance: probability miss (0.5) | selective-logic=all | position=before_char"
        in lines
    )
    chance_line = next(line for line in lines if "Chance:" in line)
    assert "secondary-filter=off" not in chance_line
    assert full_draws == 1

    from plugins.hermes_tavern.runtime_prompt_modules import session_lore_modules

    session_before = store.get_active_session(session_key)
    assert session_before is not None
    draws["count"] = 0
    modules = session_lore_modules(runtime, session_before, "moon night sky", [])
    assert [(module.name, module.content) for module in modules] == [
        ("lore:Keep", "The moon stays."),
    ]
    assert draws["count"] == 1


@pytest.mark.asyncio
async def test_lore_runtime_fallback_reimport_locks_probability_miss_after_selective_match(
    tmp_path, monkeypatch,
):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes_home"))
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store = TavernStore(tmp_path / "fallback-selective-probability.sqlite3")
    store.start_session(session_key)
    lorebook_id = store.save_lorebook(ImportedLorebook(
        name="Fallback Selective Probability",
        source="test",
        raw=["legacy"],
        entries=(
            ImportedLorebookEntry(
                id="keep", title="Keep", content="The moon stays.", keys=("moon",),
                secondary_keys=("night", "sky"), probability=1.0,
                raw={"selectiveLogic": 3},
            ),
            ImportedLorebookEntry(
                id="chance", title="Chance", content="The moon flickers.", keys=("moon",),
                secondary_keys=("night", "sky"), probability=0.5,
                raw={"selectiveLogic": 3},
            ),
        ),
    ))
    lorebook_before = deepcopy(store.get_lorebook(lorebook_id))
    entries_before = deepcopy(store.list_lorebook_entries(lorebook_id))

    exported = await TavernRuntime(store).handle_command(
        RPCommand("lore", ["export", lorebook_id], f"/rp lore export {lorebook_id}"), Event(),
    )
    export_path = _extract_export_path(exported)
    payload = json.loads(export_path.read_text(encoding="utf-8"))
    by_title = {entry["title"]: entry for entry in payload["entries"]}
    assert by_title["Keep"]["selectiveLogic"] == 3
    assert by_title["Chance"]["selectiveLogic"] == 3
    assert by_title["Keep"]["secondary_keys"] == ["night", "sky"]
    assert by_title["Chance"]["secondary_keys"] == ["night", "sky"]
    assert by_title["Chance"]["probability"] == 0.5
    assert deepcopy(store.get_lorebook(lorebook_id)) == lorebook_before
    assert deepcopy(store.list_lorebook_entries(lorebook_id)) == entries_before

    db_path = tmp_path / "reimport-selective-probability.sqlite3"
    fresh = TavernStore(db_path)
    fresh.start_session(session_key)
    runtime = TavernRuntime(fresh)
    event = Event()
    imported = await runtime.handle_command(
        RPCommand("lore", ["import", str(export_path)], "/rp lore import"), event,
    )
    bound = await runtime.handle_command(
        RPCommand(
            "lore", ["use", "Fallback Selective Probability"],
            "/rp lore use Fallback Selective Probability",
        ),
        event,
    )
    assert "Imported ST lorebook: Fallback Selective Probability" in imported
    assert "lorebook bound" in bound

    reopened = TavernStore(db_path)
    book = reopened.get_lorebook("Fallback Selective Probability")
    assert book is not None
    stored = {entry["title"]: entry for entry in reopened.list_lorebook_entries(book["id"])}
    assert json.loads(stored["Keep"]["secondary_keys_json"]) == ["night", "sky"]
    assert json.loads(stored["Chance"]["secondary_keys_json"]) == ["night", "sky"]
    assert stored["Chance"]["probability"] == 0.5
    assert json.loads(stored["Chance"]["raw_json"])["selectiveLogic"] == 3
    assert json.loads(stored["Keep"]["raw_json"])["selectiveLogic"] == 3

    runtime = TavernRuntime(reopened)
    draws = {"count": 0}

    def always_miss(_self):
        draws["count"] += 1
        return 1.0

    monkeypatch.setattr(random.Random, "random", always_miss)
    night_only = await runtime.handle_command(
        RPCommand("lore", ["test", "moon", "night"], "/rp lore test moon night"), event,
    )
    night_draws = draws["count"]
    draws["count"] = 0
    sky_only = await runtime.handle_command(
        RPCommand("lore", ["test", "moon", "sky"], "/rp lore test moon sky"), event,
    )
    sky_draws = draws["count"]
    draws["count"] = 0
    tested = await runtime.handle_command(
        RPCommand("lore", ["test", "moon", "night", "sky"], "/rp lore test moon night sky"), event,
    )
    full_draws = draws["count"]

    for partial in (night_only, sky_only):
        partial_lines = partial.splitlines()
        assert "Lorebook test: 0 matched, 2 excluded" in partial_lines[0]
        assert (
            "  - Keep: secondary key filter miss (all) | selective-logic=all | position=before_char"
            in partial_lines
        )
        assert (
            "  - Chance: secondary key filter miss (all) | selective-logic=all | position=before_char"
            in partial_lines
        )
    assert night_draws == 0
    assert sky_draws == 0

    lines = tested.splitlines()
    assert "Lorebook test: 1 matched, 1 excluded" in lines[0]
    assert "  + Keep: key match: moon | selective-logic=all | position=before_char" in lines
    assert (
        "  - Chance: probability miss (0.5) | selective-logic=all | position=before_char"
        in lines
    )
    chance_line = next(line for line in lines if "Chance:" in line)
    assert "secondary-filter=off" not in chance_line
    assert full_draws == 1

    debugged = await runtime.handle_command(
        RPCommand("lore", ["debug"], "/rp lore debug"), event,
    )
    for label in ("Keep", "Chance"):
        assert (
            f"  - {label}: enabled, keys=['moon'], secondary=2, selective-logic=all, "
            "secondary-keys=['night', 'sky'], order="
        ) in debugged

    from plugins.hermes_tavern.runtime_prompt_modules import session_lore_modules

    session_before = reopened.get_active_session(session_key)
    assert session_before is not None
    draws["count"] = 0
    modules = session_lore_modules(runtime, session_before, "moon night sky", [])
    assert [(module.name, module.content) for module in modules] == [
        ("lore:Keep", "The moon stays."),
    ]
    assert draws["count"] == 1

    def always_hit(_self):
        draws["count"] += 1
        return 0.0

    monkeypatch.setattr(random.Random, "random", always_hit)
    draws["count"] = 0
    hit = await runtime.handle_command(
        RPCommand("lore", ["test", "moon", "night", "sky"], "/rp lore test moon night sky"), event,
    )
    hit_lines = hit.splitlines()
    assert "Lorebook test: 2 matched, 0 excluded" in hit_lines[0]
    assert "  + Keep: key match: moon | selective-logic=all | position=before_char" in hit_lines
    assert "  + Chance: key match: moon | selective-logic=all | position=before_char" in hit_lines
    assert draws["count"] == 1
    draws["count"] = 0
    hit_modules = session_lore_modules(runtime, session_before, "moon night sky", [])
    assert [(module.name, module.content) for module in hit_modules] == [
        ("lore:Chance", "The moon flickers."),
        ("lore:Keep", "The moon stays."),
    ]
    assert draws["count"] == 1


@pytest.mark.asyncio
async def test_lore_runtime_fallback_reimport_locks_disabled_probability_after_selective_match(
    tmp_path, monkeypatch,
):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes_home"))
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store = TavernStore(tmp_path / "fallback-selective-disabled-probability.sqlite3")
    store.start_session(session_key)
    lorebook_id = store.save_lorebook(ImportedLorebook(
        name="Fallback Selective Disabled Probability",
        source="test",
        raw=["legacy"],
        entries=(
            ImportedLorebookEntry(
                id="keep", title="Keep", content="The moon stays.", keys=("moon",),
                secondary_keys=("night", "sky"), probability=1.0,
                raw={"selectiveLogic": 3},
            ),
            ImportedLorebookEntry(
                id="chance-off", title="Chance Off", content="The moon holds.", keys=("moon",),
                secondary_keys=("night", "sky"), probability=0.5,
                raw={"selectiveLogic": 3, "useProbability": False},
            ),
            ImportedLorebookEntry(
                id="chance-on", title="Chance On", content="The moon flickers.", keys=("moon",),
                secondary_keys=("night", "sky"), probability=0.5,
                raw={"selectiveLogic": 3},
            ),
        ),
    ))
    lorebook_before = deepcopy(store.get_lorebook(lorebook_id))
    entries_before = deepcopy(store.list_lorebook_entries(lorebook_id))

    exported = await TavernRuntime(store).handle_command(
        RPCommand("lore", ["export", lorebook_id], f"/rp lore export {lorebook_id}"), Event(),
    )
    export_path = _extract_export_path(exported)
    payload = json.loads(export_path.read_text(encoding="utf-8"))
    by_title = {entry["title"]: entry for entry in payload["entries"]}
    assert by_title["Keep"]["probability"] == 1.0
    assert by_title["Chance Off"]["probability"] == 0.5
    assert by_title["Chance On"]["probability"] == 0.5
    assert by_title["Chance Off"]["useProbability"] is False
    assert "useProbability" not in by_title["Keep"]
    assert "useProbability" not in by_title["Chance On"]
    for title in ("Keep", "Chance Off", "Chance On"):
        assert by_title[title]["selectiveLogic"] == 3
        assert by_title[title]["secondary_keys"] == ["night", "sky"]
    assert deepcopy(store.get_lorebook(lorebook_id)) == lorebook_before
    assert deepcopy(store.list_lorebook_entries(lorebook_id)) == entries_before

    db_path = tmp_path / "reimport-selective-disabled-probability.sqlite3"
    fresh = TavernStore(db_path)
    fresh.start_session(session_key)
    runtime = TavernRuntime(fresh)
    event = Event()
    imported = await runtime.handle_command(
        RPCommand("lore", ["import", str(export_path)], "/rp lore import"), event,
    )
    bound = await runtime.handle_command(
        RPCommand(
            "lore", ["use", "Fallback Selective Disabled Probability"],
            "/rp lore use Fallback Selective Disabled Probability",
        ),
        event,
    )
    assert "Imported ST lorebook: Fallback Selective Disabled Probability" in imported
    assert "lorebook bound" in bound

    reopened = TavernStore(db_path)
    book = reopened.get_lorebook("Fallback Selective Disabled Probability")
    assert book is not None
    stored = {entry["title"]: entry for entry in reopened.list_lorebook_entries(book["id"])}
    assert stored["Keep"]["probability"] == 1.0
    assert stored["Chance Off"]["probability"] == 1.0
    assert stored["Chance On"]["probability"] == 0.5
    assert json.loads(stored["Chance Off"]["raw_json"])["useProbability"] is False
    assert "useProbability" not in json.loads(stored["Keep"]["raw_json"])
    assert "useProbability" not in json.loads(stored["Chance On"]["raw_json"])
    for title in ("Keep", "Chance Off", "Chance On"):
        assert json.loads(stored[title]["secondary_keys_json"]) == ["night", "sky"]
        assert json.loads(stored[title]["raw_json"])["selectiveLogic"] == 3

    runtime = TavernRuntime(reopened)
    draws = {"count": 0}

    def always_miss(_self):
        draws["count"] += 1
        return 1.0

    monkeypatch.setattr(random.Random, "random", always_miss)
    night_only = await runtime.handle_command(
        RPCommand("lore", ["test", "moon", "night"], "/rp lore test moon night"), event,
    )
    night_draws = draws["count"]
    draws["count"] = 0
    sky_only = await runtime.handle_command(
        RPCommand("lore", ["test", "moon", "sky"], "/rp lore test moon sky"), event,
    )
    sky_draws = draws["count"]
    draws["count"] = 0
    tested = await runtime.handle_command(
        RPCommand("lore", ["test", "moon", "night", "sky"], "/rp lore test moon night sky"), event,
    )
    full_draws = draws["count"]

    for partial in (night_only, sky_only):
        partial_lines = partial.splitlines()
        assert "Lorebook test: 0 matched, 3 excluded" in partial_lines[0]
        for title in ("Keep", "Chance Off", "Chance On"):
            assert (
                f"  - {title}: secondary key filter miss (all) | selective-logic=all | position=before_char"
                in partial_lines
            )
    assert night_draws == 0
    assert sky_draws == 0

    lines = tested.splitlines()
    assert "Lorebook test: 2 matched, 1 excluded" in lines[0]
    assert "  + Keep: key match: moon | selective-logic=all | position=before_char" in lines
    assert "  + Chance Off: key match: moon | selective-logic=all | position=before_char" in lines
    assert (
        "  - Chance On: probability miss (0.5) | selective-logic=all | position=before_char"
        in lines
    )
    assert "secondary-filter=off" not in tested
    assert full_draws == 1

    from plugins.hermes_tavern.runtime_prompt_modules import session_lore_modules

    session_before = reopened.get_active_session(session_key)
    assert session_before is not None
    draws["count"] = 0
    modules = session_lore_modules(runtime, session_before, "moon night sky", [])
    assert [(module.name, module.content) for module in modules] == [
        ("lore:Chance Off", "The moon holds."),
        ("lore:Keep", "The moon stays."),
    ]
    assert draws["count"] == 1

    def always_hit(_self):
        draws["count"] += 1
        return 0.0

    monkeypatch.setattr(random.Random, "random", always_hit)
    draws["count"] = 0
    hit = await runtime.handle_command(
        RPCommand("lore", ["test", "moon", "night", "sky"], "/rp lore test moon night sky"), event,
    )
    hit_lines = hit.splitlines()
    assert "Lorebook test: 3 matched, 0 excluded" in hit_lines[0]
    assert "  + Keep: key match: moon | selective-logic=all | position=before_char" in hit_lines
    assert "  + Chance Off: key match: moon | selective-logic=all | position=before_char" in hit_lines
    assert "  + Chance On: key match: moon | selective-logic=all | position=before_char" in hit_lines
    assert draws["count"] == 1
    draws["count"] = 0
    hit_modules = session_lore_modules(runtime, session_before, "moon night sky", [])
    assert [(module.name, module.content) for module in hit_modules] == [
        ("lore:Chance Off", "The moon holds."),
        ("lore:Chance On", "The moon flickers."),
        ("lore:Keep", "The moon stays."),
    ]
    assert draws["count"] == 1


@pytest.mark.asyncio
async def test_lore_runtime_selective_not_any_mismatch_skips_probability_draw(
    tmp_path, monkeypatch,
):
    store = TavernStore(tmp_path / "selective-not-any-probability.sqlite3")
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store.start_session(session_key)
    lorebook_id = store.save_lorebook(ImportedLorebook(
        name="Selective Not Any Probability",
        source="test",
        raw=["legacy"],
        entries=(
            ImportedLorebookEntry(
                id="keep", title="Keep", content="The moon stays.", keys=("moon",),
                secondary_keys=("night", "sky"), probability=1.0,
                raw={"selectiveLogic": 2},
            ),
            ImportedLorebookEntry(
                id="chance", title="Chance", content="The moon flickers.", keys=("moon",),
                secondary_keys=("night", "sky"), probability=0.5,
                raw={"selectiveLogic": 2},
            ),
        ),
    ))
    store.set_session_lorebook(session_key, lorebook_id)

    stored = {entry["title"]: entry for entry in store.list_lorebook_entries(lorebook_id)}
    assert stored["Chance"]["probability"] == 0.5
    assert json.loads(stored["Chance"]["raw_json"])["selectiveLogic"] == 2
    assert json.loads(stored["Keep"]["raw_json"])["selectiveLogic"] == 2

    draws = {"count": 0}

    def always_miss(_self):
        draws["count"] += 1
        return 1.0

    monkeypatch.setattr(random.Random, "random", always_miss)
    runtime = TavernRuntime(store)
    event = Event()

    mismatched = await runtime.handle_command(
        RPCommand("lore", ["test", "moon", "night"], "/rp lore test moon night"), event,
    )
    mismatch_draws = draws["count"]
    mismatch_lines = mismatched.splitlines()
    assert "Lorebook test: 0 matched, 2 excluded" in mismatch_lines[0]
    assert (
        "  - Keep: secondary key filter miss (not any) | selective-logic=not-any | position=before_char"
        in mismatch_lines
    )
    assert (
        "  - Chance: secondary key filter miss (not any) | selective-logic=not-any | position=before_char"
        in mismatch_lines
    )
    chance_miss = next(line for line in mismatch_lines if "Chance:" in line)
    assert "probability miss" not in chance_miss
    assert mismatch_draws == 0

    draws["count"] = 0
    tested = await runtime.handle_command(
        RPCommand("lore", ["test", "moon"], "/rp lore test moon"), event,
    )
    lines = tested.splitlines()
    assert "Lorebook test: 1 matched, 1 excluded" in lines[0]
    assert "  + Keep: key match: moon | selective-logic=not-any | position=before_char" in lines
    assert (
        "  - Chance: probability miss (0.5) | selective-logic=not-any | position=before_char"
        in lines
    )
    assert draws["count"] == 1


@pytest.mark.asyncio
async def test_lore_runtime_fallback_reimport_not_all_mismatch_skips_probability_draw(
    tmp_path, monkeypatch,
):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes_home"))
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store = TavernStore(tmp_path / "fallback-selective-not-all-probability.sqlite3")
    store.start_session(session_key)
    lorebook_id = store.save_lorebook(ImportedLorebook(
        name="Fallback Selective Not All Probability",
        source="test",
        raw=["legacy"],
        entries=(
            ImportedLorebookEntry(
                id="keep", title="Keep", content="The moon stays.", keys=("moon",),
                secondary_keys=("night", "sky"), probability=1.0,
                raw={"selectiveLogic": 1},
            ),
            ImportedLorebookEntry(
                id="chance", title="Chance", content="The moon flickers.", keys=("moon",),
                secondary_keys=("night", "sky"), probability=0.5,
                raw={"selectiveLogic": 1},
            ),
        ),
    ))
    lorebook_before = deepcopy(store.get_lorebook(lorebook_id))
    entries_before = deepcopy(store.list_lorebook_entries(lorebook_id))

    exported = await TavernRuntime(store).handle_command(
        RPCommand("lore", ["export", lorebook_id], f"/rp lore export {lorebook_id}"), Event(),
    )
    export_path = _extract_export_path(exported)
    payload = json.loads(export_path.read_text(encoding="utf-8"))
    by_title = {entry["title"]: entry for entry in payload["entries"]}
    assert by_title["Keep"]["selectiveLogic"] == 1
    assert by_title["Chance"]["selectiveLogic"] == 1
    assert by_title["Keep"]["secondary_keys"] == ["night", "sky"]
    assert by_title["Chance"]["secondary_keys"] == ["night", "sky"]
    assert by_title["Keep"]["probability"] == 1.0
    assert by_title["Chance"]["probability"] == 0.5
    assert deepcopy(store.get_lorebook(lorebook_id)) == lorebook_before
    assert deepcopy(store.list_lorebook_entries(lorebook_id)) == entries_before

    db_path = tmp_path / "reimport-selective-not-all-probability.sqlite3"
    fresh = TavernStore(db_path)
    fresh.start_session(session_key)
    runtime = TavernRuntime(fresh)
    event = Event()
    imported = await runtime.handle_command(
        RPCommand("lore", ["import", str(export_path)], "/rp lore import"), event,
    )
    bound = await runtime.handle_command(
        RPCommand(
            "lore", ["use", "Fallback Selective Not All Probability"],
            "/rp lore use Fallback Selective Not All Probability",
        ),
        event,
    )
    assert "Imported ST lorebook: Fallback Selective Not All Probability" in imported
    assert "lorebook bound" in bound

    reopened = TavernStore(db_path)
    book = reopened.get_lorebook("Fallback Selective Not All Probability")
    assert book is not None
    stored = {entry["title"]: entry for entry in reopened.list_lorebook_entries(book["id"])}
    assert json.loads(stored["Keep"]["secondary_keys_json"]) == ["night", "sky"]
    assert json.loads(stored["Chance"]["secondary_keys_json"]) == ["night", "sky"]
    assert stored["Keep"]["probability"] == 1.0
    assert stored["Chance"]["probability"] == 0.5
    assert json.loads(stored["Chance"]["raw_json"])["selectiveLogic"] == 1
    assert json.loads(stored["Keep"]["raw_json"])["selectiveLogic"] == 1

    runtime = TavernRuntime(reopened)
    draws = {"count": 0}

    def always_miss(_self):
        draws["count"] += 1
        return 1.0

    monkeypatch.setattr(random.Random, "random", always_miss)
    suffix = "| selective-logic=not-all | position=before_char"

    draws["count"] = 0
    full = await runtime.handle_command(
        RPCommand("lore", ["test", "moon", "night", "sky"], "/rp lore test moon night sky"), event,
    )
    full_draws = draws["count"]
    full_lines = full.splitlines()
    assert "Lorebook test: 0 matched, 2 excluded" in full_lines[0]
    assert (
        "  - Keep: secondary key filter miss (not all) | selective-logic=not-all | position=before_char"
        in full_lines
    )
    assert (
        "  - Chance: secondary key filter miss (not all) | selective-logic=not-all | position=before_char"
        in full_lines
    )
    assert "probability miss" not in full
    assert all(suffix in line for line in full_lines if line.startswith("  + ") or line.startswith("  - "))
    assert full_draws == 0

    draws["count"] = 0
    night_only = await runtime.handle_command(
        RPCommand("lore", ["test", "moon", "night"], "/rp lore test moon night"), event,
    )
    night_draws = draws["count"]
    night_lines = night_only.splitlines()
    assert "Lorebook test: 1 matched, 1 excluded" in night_lines[0]
    assert "  + Keep: key match: moon | selective-logic=not-all | position=before_char" in night_lines
    assert (
        "  - Chance: probability miss (0.5) | selective-logic=not-all | position=before_char"
        in night_lines
    )
    assert all(suffix in line for line in night_lines if line.startswith("  + ") or line.startswith("  - "))
    assert night_draws == 1

    draws["count"] = 0
    sky_only = await runtime.handle_command(
        RPCommand("lore", ["test", "moon", "sky"], "/rp lore test moon sky"), event,
    )
    sky_draws = draws["count"]
    sky_lines = sky_only.splitlines()
    assert "Lorebook test: 1 matched, 1 excluded" in sky_lines[0]
    assert "  + Keep: key match: moon | selective-logic=not-all | position=before_char" in sky_lines
    assert (
        "  - Chance: probability miss (0.5) | selective-logic=not-all | position=before_char"
        in sky_lines
    )
    assert all(suffix in line for line in sky_lines if line.startswith("  + ") or line.startswith("  - "))
    assert sky_draws == 1

    debugged = await runtime.handle_command(
        RPCommand("lore", ["debug"], "/rp lore debug"), event,
    )
    for label in ("Keep", "Chance"):
        assert (
            f"  - {label}: enabled, keys=['moon'], secondary=2, selective-logic=not-all, "
            "secondary-keys=['night', 'sky'], order="
        ) in debugged


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("logic", "logic_label", "cases"),
    [
        (
            3,
            "all",
            (
                (
                    "moon night",
                    0,
                    "Lorebook test: 0 matched, 2 excluded",
                    (
                        "  - First: secondary key filter miss (all) | selective-logic=all | position=before_char",
                        "  - Second: secondary key filter miss (all) | selective-logic=all | position=before_char",
                    ),
                    [],
                ),
                (
                    "moon night star",
                    1,
                    "Lorebook test: 1 matched, 1 excluded",
                    (
                        "  + Second: key match: moon | selective-logic=all | position=before_char",
                        "  - First: secondary key filter miss (all) | selective-logic=all | position=before_char",
                    ),
                    [("lore:Second", "The moon marks the star.")],
                ),
                (
                    "moon night sky",
                    1,
                    "Lorebook test: 1 matched, 1 excluded",
                    (
                        "  + First: key match: moon | selective-logic=all | position=before_char",
                        "  - Second: secondary key filter miss (all) | selective-logic=all | position=before_char",
                    ),
                    [("lore:First", "The moon lights the sky.")],
                ),
                (
                    "moon night sky star",
                    2,
                    "Lorebook test: 1 matched, 1 excluded",
                    (
                        "  + First: key match: moon | selective-logic=all | position=before_char",
                        "  - Second: probability miss (0.5) | selective-logic=all | position=before_char",
                    ),
                    [("lore:First", "The moon lights the sky.")],
                ),
            ),
        ),
        (
            0,
            "any",
            (
                (
                    "moon",
                    0,
                    "Lorebook test: 0 matched, 2 excluded",
                    (
                        "  - First: secondary key filter miss | selective-logic=any | position=before_char",
                        "  - Second: secondary key filter miss | selective-logic=any | position=before_char",
                    ),
                    [],
                ),
                (
                    "moon star",
                    1,
                    "Lorebook test: 1 matched, 1 excluded",
                    (
                        "  + Second: key match: moon | selective-logic=any | position=before_char",
                        "  - First: secondary key filter miss | selective-logic=any | position=before_char",
                    ),
                    [("lore:Second", "The moon marks the star.")],
                ),
                (
                    "moon sky",
                    1,
                    "Lorebook test: 1 matched, 1 excluded",
                    (
                        "  + First: key match: moon | selective-logic=any | position=before_char",
                        "  - Second: secondary key filter miss | selective-logic=any | position=before_char",
                    ),
                    [("lore:First", "The moon lights the sky.")],
                ),
                (
                    "moon night",
                    2,
                    "Lorebook test: 1 matched, 1 excluded",
                    (
                        "  + First: key match: moon | selective-logic=any | position=before_char",
                        "  - Second: probability miss (0.5) | selective-logic=any | position=before_char",
                    ),
                    [("lore:First", "The moon lights the sky.")],
                ),
            ),
        ),
        (
            2,
            "not-any",
            (
                (
                    "moon night",
                    0,
                    "Lorebook test: 0 matched, 2 excluded",
                    (
                        "  - First: secondary key filter miss (not any) | selective-logic=not-any | position=before_char",
                        "  - Second: secondary key filter miss (not any) | selective-logic=not-any | position=before_char",
                    ),
                    [],
                ),
                (
                    "moon sky",
                    1,
                    "Lorebook test: 1 matched, 1 excluded",
                    (
                        "  + Second: key match: moon | selective-logic=not-any | position=before_char",
                        "  - First: secondary key filter miss (not any) | selective-logic=not-any | position=before_char",
                    ),
                    [("lore:Second", "The moon marks the star.")],
                ),
                (
                    "moon star",
                    1,
                    "Lorebook test: 1 matched, 1 excluded",
                    (
                        "  + First: key match: moon | selective-logic=not-any | position=before_char",
                        "  - Second: secondary key filter miss (not any) | selective-logic=not-any | position=before_char",
                    ),
                    [("lore:First", "The moon lights the sky.")],
                ),
                (
                    "moon",
                    2,
                    "Lorebook test: 1 matched, 1 excluded",
                    (
                        "  + First: key match: moon | selective-logic=not-any | position=before_char",
                        "  - Second: probability miss (0.5) | selective-logic=not-any | position=before_char",
                    ),
                    [("lore:First", "The moon lights the sky.")],
                ),
            ),
        ),
    ],
    ids=["and-all", "and-any", "not-any"],
)
async def test_lore_runtime_fallback_reimport_and_all_preserves_probability_draw_order(
    tmp_path, monkeypatch, logic, logic_label, cases,
):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes_home"))
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store = TavernStore(tmp_path / "fallback-and-all-draw-order.sqlite3")
    store.start_session(session_key)
    lorebook_id = store.save_lorebook(ImportedLorebook(
        name="Fallback And All Draw Order",
        source="test",
        raw=["legacy"],
        entries=(
            ImportedLorebookEntry(
                id="first", title="First", content="The moon lights the sky.", keys=("moon",),
                secondary_keys=("night", "sky"), probability=0.5, insertion_order=10,
                raw={"selectiveLogic": logic},
            ),
            ImportedLorebookEntry(
                id="second", title="Second", content="The moon marks the star.", keys=("moon",),
                secondary_keys=("night", "star"), probability=0.5, insertion_order=20,
                raw={"selectiveLogic": logic},
            ),
        ),
    ))
    lorebook_before = deepcopy(store.get_lorebook(lorebook_id))
    entries_before = deepcopy(store.list_lorebook_entries(lorebook_id))
    assert len(entries_before) == 2
    assert [entry["title"] for entry in entries_before] == ["First", "Second"]
    assert [entry["insertion_order"] for entry in entries_before] == [10, 20]
    assert [entry["probability"] for entry in entries_before] == [0.5, 0.5]
    assert entries_before[0]["priority"] == entries_before[1]["priority"]
    for entry in entries_before:
        stored_logic = json.loads(entry["raw_json"])["selectiveLogic"]
        assert type(stored_logic) is int and stored_logic == logic
    source_snapshot = _canonical_json({
        "lorebook": lorebook_before,
        "entries": entries_before,
    })

    exported = await TavernRuntime(store).handle_command(
        RPCommand("lore", ["export", lorebook_id], f"/rp lore export {lorebook_id}"), Event(),
    )
    export_path = _extract_export_path(exported)
    payload = json.loads(export_path.read_text(encoding="utf-8"))
    assert len(payload["entries"]) == 2
    assert [entry["title"] for entry in payload["entries"]] == ["First", "Second"]
    by_title = {entry["title"]: entry for entry in payload["entries"]}
    for title in ("First", "Second"):
        exported_logic = by_title[title]["selectiveLogic"]
        assert type(exported_logic) is int and exported_logic == logic
    assert by_title["First"]["secondary_keys"] == ["night", "sky"]
    assert by_title["Second"]["secondary_keys"] == ["night", "star"]
    assert by_title["First"]["probability"] == 0.5
    assert by_title["Second"]["probability"] == 0.5
    assert by_title["First"]["insertion_order"] == 10
    assert by_title["Second"]["insertion_order"] == 20
    assert by_title["First"]["priority"] == by_title["Second"]["priority"]
    assert deepcopy(store.get_lorebook(lorebook_id)) == lorebook_before
    assert deepcopy(store.list_lorebook_entries(lorebook_id)) == entries_before
    assert _canonical_json({
        "lorebook": store.get_lorebook(lorebook_id),
        "entries": store.list_lorebook_entries(lorebook_id),
    }) == source_snapshot

    db_path = tmp_path / "reimport-and-all-draw-order.sqlite3"
    fresh = TavernStore(db_path)
    fresh.start_session(session_key)
    runtime = TavernRuntime(fresh)
    event = Event()
    imported = await runtime.handle_command(
        RPCommand("lore", ["import", str(export_path)], "/rp lore import"), event,
    )
    bound = await runtime.handle_command(
        RPCommand(
            "lore", ["use", "Fallback And All Draw Order"],
            "/rp lore use Fallback And All Draw Order",
        ),
        event,
    )
    assert "Imported ST lorebook: Fallback And All Draw Order" in imported
    assert "lorebook bound" in bound

    reopened = TavernStore(db_path)
    book = reopened.get_lorebook("Fallback And All Draw Order")
    assert book is not None
    ordered = reopened.list_lorebook_entries(book["id"])
    assert len(ordered) == 2
    assert [entry["title"] for entry in ordered] == ["First", "Second"]
    assert [entry["insertion_order"] for entry in ordered] == [10, 20]
    assert ordered[0]["priority"] == ordered[1]["priority"]
    stored = {entry["title"]: entry for entry in ordered}
    assert json.loads(stored["First"]["secondary_keys_json"]) == ["night", "sky"]
    assert json.loads(stored["Second"]["secondary_keys_json"]) == ["night", "star"]
    assert stored["First"]["probability"] == 0.5
    assert stored["Second"]["probability"] == 0.5
    for title in ("First", "Second"):
        stored_logic = json.loads(stored[title]["raw_json"])["selectiveLogic"]
        assert type(stored_logic) is int and stored_logic == logic
    reopened_snapshot = _canonical_json({
        "lorebook": book,
        "entries": ordered,
    })

    runtime = TavernRuntime(reopened)
    sequence = (0.1, 0.9)
    draw_state = {"consumed": [], "expected": ()}

    def sequenced_random(_self):
        if len(draw_state["consumed"]) >= len(draw_state["expected"]):
            raise AssertionError("unexpected probability draw")
        value = draw_state["expected"][len(draw_state["consumed"])]
        draw_state["consumed"].append(value)
        return value

    def reset_draws(expected_draws):
        draw_state["consumed"] = []
        draw_state["expected"] = sequence[:expected_draws]

    monkeypatch.setattr(random.Random, "random", sequenced_random)
    suffix = f"| selective-logic={logic_label} | position=before_char"
    session = reopened.get_active_session(session_key)
    assert session is not None
    from plugins.hermes_tavern.runtime_prompt_modules import session_lore_modules

    for message, expected_draws, total, expected_lines, expected_modules in cases:
        expected_consumed = list(sequence[:expected_draws])
        reset_draws(expected_draws)
        tested = await runtime.handle_command(
            RPCommand("lore", ["test", *message.split()], f"/rp lore test {message}"), event,
        )
        lines = tested.splitlines()
        assert total in lines[0]
        actual = [
            line
            for line in lines
            if line.startswith("  + ") or line.startswith("  - ")
        ]
        assert actual == list(expected_lines)
        assert all(line.startswith("  + ") or line.startswith("  - ") for line in actual)
        assert all(suffix in line for line in actual)
        if expected_draws < 2:
            assert "probability miss" not in tested
        assert draw_state["consumed"] == expected_consumed
        assert _canonical_json({
            "lorebook": reopened.get_lorebook(book["id"]),
            "entries": reopened.list_lorebook_entries(book["id"]),
        }) == reopened_snapshot

        reset_draws(expected_draws)
        modules = session_lore_modules(runtime, session, message, [])
        assert [(module.name, module.content) for module in modules] == expected_modules
        assert draw_state["consumed"] == expected_consumed
        assert _canonical_json({
            "lorebook": reopened.get_lorebook(book["id"]),
            "entries": reopened.list_lorebook_entries(book["id"]),
        }) == reopened_snapshot


@pytest.mark.asyncio
async def test_lore_runtime_fallback_reimport_priority_precedes_insertion_order_for_probability_draws(
    tmp_path, monkeypatch,
):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes_home"))
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store = TavernStore(tmp_path / "fallback-priority-draw-order.sqlite3")
    store.start_session(session_key)
    lorebook_id = store.save_lorebook(ImportedLorebook(
        name="Fallback Priority Draw Order",
        source="test",
        raw=["legacy"],
        entries=(
            ImportedLorebookEntry(
                id="first", title="First", content="First lore.", keys=("moon",),
                probability=0.5, insertion_order=10, priority=1,
            ),
            ImportedLorebookEntry(
                id="second", title="Second", content="Second lore.", keys=("moon",),
                probability=0.5, insertion_order=20, priority=2,
            ),
        ),
    ))
    lorebook_before = deepcopy(store.get_lorebook(lorebook_id))
    entries_before = deepcopy(store.list_lorebook_entries(lorebook_id))
    assert len(entries_before) == 2
    assert [entry["title"] for entry in entries_before] == ["Second", "First"]
    assert [entry["insertion_order"] for entry in entries_before] == [20, 10]
    assert [entry["priority"] for entry in entries_before] == [2, 1]
    assert [entry["probability"] for entry in entries_before] == [0.5, 0.5]
    assert [json.loads(entry["keys_json"]) for entry in entries_before] == [["moon"], ["moon"]]
    source_snapshot = _canonical_json({
        "lorebook": lorebook_before,
        "entries": entries_before,
    })

    exported = await TavernRuntime(store).handle_command(
        RPCommand("lore", ["export", lorebook_id], f"/rp lore export {lorebook_id}"), Event(),
    )
    export_path = _extract_export_path(exported)
    payload = json.loads(export_path.read_text(encoding="utf-8"))
    assert len(payload["entries"]) == 2
    assert [entry["title"] for entry in payload["entries"]] == ["Second", "First"]
    by_title = {entry["title"]: entry for entry in payload["entries"]}
    assert by_title["First"]["keys"] == ["moon"]
    assert by_title["Second"]["keys"] == ["moon"]
    assert by_title["First"]["probability"] == 0.5
    assert by_title["Second"]["probability"] == 0.5
    assert by_title["First"]["insertion_order"] == 10
    assert by_title["Second"]["insertion_order"] == 20
    assert by_title["First"]["priority"] == 1
    assert by_title["Second"]["priority"] == 2
    assert deepcopy(store.get_lorebook(lorebook_id)) == lorebook_before
    assert deepcopy(store.list_lorebook_entries(lorebook_id)) == entries_before
    assert _canonical_json({
        "lorebook": store.get_lorebook(lorebook_id),
        "entries": store.list_lorebook_entries(lorebook_id),
    }) == source_snapshot

    db_path = tmp_path / "reimport-priority-draw-order.sqlite3"
    fresh = TavernStore(db_path)
    fresh.start_session(session_key)
    runtime = TavernRuntime(fresh)
    event = Event()
    imported = await runtime.handle_command(
        RPCommand("lore", ["import", str(export_path)], "/rp lore import"), event,
    )
    bound = await runtime.handle_command(
        RPCommand(
            "lore", ["use", "Fallback Priority Draw Order"],
            "/rp lore use Fallback Priority Draw Order",
        ),
        event,
    )
    assert "Imported ST lorebook: Fallback Priority Draw Order" in imported
    assert "lorebook bound" in bound

    reopened = TavernStore(db_path)
    book = reopened.get_lorebook("Fallback Priority Draw Order")
    assert book is not None
    ordered = reopened.list_lorebook_entries(book["id"])
    assert len(ordered) == 2
    assert [entry["title"] for entry in ordered] == ["Second", "First"]
    assert [entry["insertion_order"] for entry in ordered] == [20, 10]
    assert [entry["priority"] for entry in ordered] == [2, 1]
    stored = {entry["title"]: entry for entry in ordered}
    assert json.loads(stored["First"]["keys_json"]) == ["moon"]
    assert json.loads(stored["Second"]["keys_json"]) == ["moon"]
    assert stored["First"]["probability"] == 0.5
    assert stored["Second"]["probability"] == 0.5
    assert stored["First"]["insertion_order"] == 10
    assert stored["Second"]["insertion_order"] == 20
    assert stored["First"]["priority"] == 1
    assert stored["Second"]["priority"] == 2
    reopened_snapshot = _canonical_json({
        "lorebook": book,
        "entries": ordered,
    })

    runtime = TavernRuntime(reopened)
    sequence = (0.1, 0.9)
    draws = {"count": 0, "index": 0}

    def sequenced_random(_self):
        if draws["index"] >= len(sequence):
            raise AssertionError("unexpected probability draw")
        value = sequence[draws["index"]]
        draws["index"] += 1
        draws["count"] += 1
        return value

    def reset_draws():
        draws["count"] = 0
        draws["index"] = 0

    monkeypatch.setattr(random.Random, "random", sequenced_random)
    session = reopened.get_active_session(session_key)
    assert session is not None
    from plugins.hermes_tavern.runtime_prompt_modules import session_lore_modules

    reset_draws()
    tested = await runtime.handle_command(
        RPCommand("lore", ["test", "moon"], "/rp lore test moon"), event,
    )
    lines = tested.splitlines()
    assert "Lorebook test: 1 matched, 1 excluded" in lines[0]
    actual = [
        line
        for line in lines
        if line.startswith("  + ") or line.startswith("  - ")
    ]
    assert actual == [
        "  + Second: key match: moon | position=before_char",
        "  - First: probability miss (0.5) | position=before_char",
    ]
    assert draws["count"] == 2
    assert _canonical_json({
        "lorebook": store.get_lorebook(lorebook_id),
        "entries": store.list_lorebook_entries(lorebook_id),
    }) == source_snapshot
    assert _canonical_json({
        "lorebook": reopened.get_lorebook(book["id"]),
        "entries": reopened.list_lorebook_entries(book["id"]),
    }) == reopened_snapshot

    reset_draws()
    modules = session_lore_modules(runtime, session, "moon", [])
    assert [(module.name, module.content) for module in modules] == [("lore:Second", "Second lore.")]
    assert draws["count"] == 2
    assert _canonical_json({
        "lorebook": store.get_lorebook(lorebook_id),
        "entries": store.list_lorebook_entries(lorebook_id),
    }) == source_snapshot
    assert _canonical_json({
        "lorebook": reopened.get_lorebook(book["id"]),
        "entries": reopened.list_lorebook_entries(book["id"]),
    }) == reopened_snapshot


def _set_lorebook_entry_created_at(store, lorebook_id, timestamps):
    with store.connect() as conn:
        for title, created_at in timestamps.items():
            cursor = conn.execute(
                "UPDATE lorebook_entries SET created_at = ? WHERE lorebook_id = ? AND title = ?",
                (created_at, lorebook_id, title),
            )
            assert cursor.rowcount == 1


@pytest.mark.asyncio
async def test_lore_runtime_fallback_reimport_created_at_breaks_probability_draw_ties(
    tmp_path, monkeypatch,
):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes_home"))
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store = TavernStore(tmp_path / "fallback-created-at-draw-order.sqlite3")
    store.start_session(session_key)
    lorebook_id = store.save_lorebook(ImportedLorebook(
        name="Fallback Created At Draw Order",
        source="test",
        raw=["legacy"],
        entries=(
            ImportedLorebookEntry(
                id="alpha", title="Alpha", content="Alpha lore.", keys=("moon",),
                probability=0.5, insertion_order=10, priority=2,
            ),
            ImportedLorebookEntry(
                id="zulu", title="Zulu", content="Zulu lore.", keys=("moon",),
                probability=0.5, insertion_order=10, priority=2,
            ),
        ),
    ))
    source_alpha_earlier = {
        "Alpha": "2026-05-23T00:00:00+00:00",
        "Zulu": "2026-05-23T00:00:01+00:00",
    }
    _set_lorebook_entry_created_at(store, lorebook_id, source_alpha_earlier)
    store = TavernStore(tmp_path / "fallback-created-at-draw-order.sqlite3")
    lorebook_before = deepcopy(store.get_lorebook(lorebook_id))
    entries_before = deepcopy(store.list_lorebook_entries(lorebook_id))
    assert len(entries_before) == 2
    assert [entry["title"] for entry in entries_before] == ["Alpha", "Zulu"]
    assert [entry["created_at"] for entry in entries_before] == [
        source_alpha_earlier["Alpha"],
        source_alpha_earlier["Zulu"],
    ]
    assert [entry["insertion_order"] for entry in entries_before] == [10, 10]
    assert [entry["priority"] for entry in entries_before] == [2, 2]
    assert [entry["probability"] for entry in entries_before] == [0.5, 0.5]
    assert [json.loads(entry["keys_json"]) for entry in entries_before] == [["moon"], ["moon"]]
    assert entries_before[0]["content"] == "Alpha lore."
    assert entries_before[1]["content"] == "Zulu lore."
    source_snapshot = _canonical_json({
        "lorebook": lorebook_before,
        "entries": entries_before,
    })

    exported = await TavernRuntime(store).handle_command(
        RPCommand("lore", ["export", lorebook_id], f"/rp lore export {lorebook_id}"), Event(),
    )
    export_path = _extract_export_path(exported)
    payload = json.loads(export_path.read_text(encoding="utf-8"))
    assert len(payload["entries"]) == 2
    assert [entry["title"] for entry in payload["entries"]] == ["Alpha", "Zulu"]
    by_title = {entry["title"]: entry for entry in payload["entries"]}
    assert by_title["Alpha"]["keys"] == ["moon"]
    assert by_title["Zulu"]["keys"] == ["moon"]
    assert by_title["Alpha"]["probability"] == 0.5
    assert by_title["Zulu"]["probability"] == 0.5
    assert by_title["Alpha"]["insertion_order"] == 10
    assert by_title["Zulu"]["insertion_order"] == 10
    assert by_title["Alpha"]["priority"] == 2
    assert by_title["Zulu"]["priority"] == 2
    assert by_title["Alpha"]["content"] == "Alpha lore."
    assert by_title["Zulu"]["content"] == "Zulu lore."
    assert deepcopy(store.get_lorebook(lorebook_id)) == lorebook_before
    assert deepcopy(store.list_lorebook_entries(lorebook_id)) == entries_before
    assert _canonical_json({
        "lorebook": store.get_lorebook(lorebook_id),
        "entries": store.list_lorebook_entries(lorebook_id),
    }) == source_snapshot

    db_path = tmp_path / "reimport-created-at-draw-order.sqlite3"
    fresh = TavernStore(db_path)
    fresh.start_session(session_key)
    runtime = TavernRuntime(fresh)
    event = Event()
    imported = await runtime.handle_command(
        RPCommand("lore", ["import", str(export_path)], "/rp lore import"), event,
    )
    bound = await runtime.handle_command(
        RPCommand(
            "lore", ["use", "Fallback Created At Draw Order"],
            "/rp lore use Fallback Created At Draw Order",
        ),
        event,
    )
    assert "Imported ST lorebook: Fallback Created At Draw Order" in imported
    assert "lorebook bound" in bound

    imported_book = fresh.get_lorebook("Fallback Created At Draw Order")
    assert imported_book is not None
    imported_entries = fresh.list_lorebook_entries(imported_book["id"])
    assert len(imported_entries) == 2
    imported_by_title = {entry["title"]: entry for entry in imported_entries}
    assert set(imported_by_title) == {"Alpha", "Zulu"}
    assert json.loads(imported_by_title["Alpha"]["keys_json"]) == ["moon"]
    assert json.loads(imported_by_title["Zulu"]["keys_json"]) == ["moon"]
    assert imported_by_title["Alpha"]["probability"] == 0.5
    assert imported_by_title["Zulu"]["probability"] == 0.5
    assert imported_by_title["Alpha"]["insertion_order"] == 10
    assert imported_by_title["Zulu"]["insertion_order"] == 10
    assert imported_by_title["Alpha"]["priority"] == 2
    assert imported_by_title["Zulu"]["priority"] == 2
    assert imported_by_title["Alpha"]["content"] == "Alpha lore."
    assert imported_by_title["Zulu"]["content"] == "Zulu lore."

    reopened_zulu_earlier = {
        "Zulu": "2026-05-23T00:00:00+00:00",
        "Alpha": "2026-05-23T00:00:01+00:00",
    }
    _set_lorebook_entry_created_at(fresh, imported_book["id"], reopened_zulu_earlier)
    reopened = TavernStore(db_path)
    book = reopened.get_lorebook("Fallback Created At Draw Order")
    assert book is not None
    ordered = reopened.list_lorebook_entries(book["id"])
    assert len(ordered) == 2
    assert [entry["title"] for entry in ordered] == ["Zulu", "Alpha"]
    assert [entry["created_at"] for entry in ordered] == [
        reopened_zulu_earlier["Zulu"],
        reopened_zulu_earlier["Alpha"],
    ]
    assert [entry["insertion_order"] for entry in ordered] == [10, 10]
    assert [entry["priority"] for entry in ordered] == [2, 2]
    stored = {entry["title"]: entry for entry in ordered}
    assert json.loads(stored["Alpha"]["keys_json"]) == ["moon"]
    assert json.loads(stored["Zulu"]["keys_json"]) == ["moon"]
    assert stored["Alpha"]["probability"] == 0.5
    assert stored["Zulu"]["probability"] == 0.5
    assert stored["Alpha"]["content"] == "Alpha lore."
    assert stored["Zulu"]["content"] == "Zulu lore."
    reopened_snapshot = _canonical_json({
        "lorebook": book,
        "entries": ordered,
    })

    runtime = TavernRuntime(reopened)
    sequence = (0.1, 0.9)
    draws = {"count": 0, "index": 0}

    def sequenced_random(_self):
        if draws["index"] >= len(sequence):
            raise AssertionError("unexpected probability draw")
        value = sequence[draws["index"]]
        draws["index"] += 1
        draws["count"] += 1
        return value

    def reset_draws():
        draws["count"] = 0
        draws["index"] = 0

    monkeypatch.setattr(random.Random, "random", sequenced_random)
    session = reopened.get_active_session(session_key)
    assert session is not None
    from plugins.hermes_tavern.runtime_prompt_modules import session_lore_modules

    def assert_snapshots(active_store, active_snapshot):
        assert _canonical_json({
            "lorebook": store.get_lorebook(lorebook_id),
            "entries": store.list_lorebook_entries(lorebook_id),
        }) == source_snapshot
        assert _canonical_json({
            "lorebook": active_store.get_lorebook(book["id"]),
            "entries": active_store.list_lorebook_entries(book["id"]),
        }) == active_snapshot

    reset_draws()
    tested = await runtime.handle_command(
        RPCommand("lore", ["test", "moon"], "/rp lore test moon"), event,
    )
    lines = tested.splitlines()
    assert "Lorebook test: 1 matched, 1 excluded" in lines[0]
    actual = [
        line
        for line in lines
        if line.startswith("  + ") or line.startswith("  - ")
    ]
    assert actual == [
        "  + Zulu: key match: moon | position=before_char",
        "  - Alpha: probability miss (0.5) | position=before_char",
    ]
    assert draws["count"] == 2
    assert_snapshots(reopened, reopened_snapshot)

    reset_draws()
    modules = session_lore_modules(runtime, session, "moon", [])
    assert [(module.name, module.content) for module in modules] == [("lore:Zulu", "Zulu lore.")]
    assert draws["count"] == 2
    assert_snapshots(reopened, reopened_snapshot)

    reopened_alpha_earlier = {
        "Alpha": "2026-05-23T00:00:00+00:00",
        "Zulu": "2026-05-23T00:00:01+00:00",
    }
    _set_lorebook_entry_created_at(reopened, book["id"], reopened_alpha_earlier)
    reversed_store = TavernStore(db_path)
    reversed_book = reversed_store.get_lorebook("Fallback Created At Draw Order")
    assert reversed_book is not None
    reversed_ordered = reversed_store.list_lorebook_entries(reversed_book["id"])
    assert [entry["title"] for entry in reversed_ordered] == ["Alpha", "Zulu"]
    assert [entry["created_at"] for entry in reversed_ordered] == [
        reopened_alpha_earlier["Alpha"],
        reopened_alpha_earlier["Zulu"],
    ]
    reversed_snapshot = _canonical_json({
        "lorebook": reversed_book,
        "entries": reversed_ordered,
    })
    reversed_runtime = TavernRuntime(reversed_store)
    reversed_session = reversed_store.get_active_session(session_key)
    assert reversed_session is not None

    reset_draws()
    reversed_tested = await reversed_runtime.handle_command(
        RPCommand("lore", ["test", "moon"], "/rp lore test moon"), event,
    )
    reversed_lines = reversed_tested.splitlines()
    assert "Lorebook test: 1 matched, 1 excluded" in reversed_lines[0]
    reversed_actual = [
        line
        for line in reversed_lines
        if line.startswith("  + ") or line.startswith("  - ")
    ]
    assert reversed_actual == [
        "  + Alpha: key match: moon | position=before_char",
        "  - Zulu: probability miss (0.5) | position=before_char",
    ]
    assert draws["count"] == 2
    assert_snapshots(reversed_store, reversed_snapshot)

    reset_draws()
    reversed_modules = session_lore_modules(reversed_runtime, reversed_session, "moon", [])
    assert [(module.name, module.content) for module in reversed_modules] == [
        ("lore:Alpha", "Alpha lore."),
    ]
    assert draws["count"] == 2
    assert_snapshots(reversed_store, reversed_snapshot)


@pytest.mark.asyncio
async def test_lore_runtime_fallback_reimport_insertion_order_precedes_created_at_for_probability_draws(
    tmp_path, monkeypatch,
):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes_home"))
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store = TavernStore(tmp_path / "fallback-insertion-order-draw-order.sqlite3")
    store.start_session(session_key)
    lorebook_id = store.save_lorebook(ImportedLorebook(
        name="Fallback Insertion Order Draw Order",
        source="test",
        raw=["legacy"],
        entries=(
            ImportedLorebookEntry(
                id="alpha", title="Alpha", content="Alpha lore.", keys=("moon",),
                probability=0.5, insertion_order=20, priority=2,
            ),
            ImportedLorebookEntry(
                id="zulu", title="Zulu", content="Zulu lore.", keys=("moon",),
                probability=0.5, insertion_order=10, priority=2,
            ),
        ),
    ))
    source_alpha_earlier = {
        "Alpha": "2026-05-23T00:00:00+00:00",
        "Zulu": "2026-05-23T00:00:01+00:00",
    }
    _set_lorebook_entry_created_at(store, lorebook_id, source_alpha_earlier)
    store = TavernStore(tmp_path / "fallback-insertion-order-draw-order.sqlite3")
    lorebook_before = deepcopy(store.get_lorebook(lorebook_id))
    entries_before = deepcopy(store.list_lorebook_entries(lorebook_id))
    assert len(entries_before) == 2
    assert [entry["title"] for entry in entries_before] == ["Zulu", "Alpha"]
    assert [entry["created_at"] for entry in entries_before] == [
        source_alpha_earlier["Zulu"],
        source_alpha_earlier["Alpha"],
    ]
    assert [entry["insertion_order"] for entry in entries_before] == [10, 20]
    assert [entry["priority"] for entry in entries_before] == [2, 2]
    assert [entry["probability"] for entry in entries_before] == [0.5, 0.5]
    assert [json.loads(entry["keys_json"]) for entry in entries_before] == [["moon"], ["moon"]]
    assert entries_before[0]["content"] == "Zulu lore."
    assert entries_before[1]["content"] == "Alpha lore."
    source_snapshot = _canonical_json({
        "lorebook": lorebook_before,
        "entries": entries_before,
    })

    exported = await TavernRuntime(store).handle_command(
        RPCommand("lore", ["export", lorebook_id], f"/rp lore export {lorebook_id}"), Event(),
    )
    export_path = _extract_export_path(exported)
    payload = json.loads(export_path.read_text(encoding="utf-8"))
    assert len(payload["entries"]) == 2
    assert [entry["title"] for entry in payload["entries"]] == ["Zulu", "Alpha"]
    by_title = {entry["title"]: entry for entry in payload["entries"]}
    assert by_title["Zulu"]["keys"] == ["moon"]
    assert by_title["Alpha"]["keys"] == ["moon"]
    assert by_title["Zulu"]["probability"] == 0.5
    assert by_title["Alpha"]["probability"] == 0.5
    assert by_title["Zulu"]["insertion_order"] == 10
    assert by_title["Alpha"]["insertion_order"] == 20
    assert by_title["Zulu"]["priority"] == 2
    assert by_title["Alpha"]["priority"] == 2
    assert by_title["Zulu"]["content"] == "Zulu lore."
    assert by_title["Alpha"]["content"] == "Alpha lore."
    assert deepcopy(store.get_lorebook(lorebook_id)) == lorebook_before
    assert deepcopy(store.list_lorebook_entries(lorebook_id)) == entries_before
    assert _canonical_json({
        "lorebook": store.get_lorebook(lorebook_id),
        "entries": store.list_lorebook_entries(lorebook_id),
    }) == source_snapshot

    db_path = tmp_path / "reimport-insertion-order-draw-order.sqlite3"
    fresh = TavernStore(db_path)
    fresh.start_session(session_key)
    runtime = TavernRuntime(fresh)
    event = Event()
    imported = await runtime.handle_command(
        RPCommand("lore", ["import", str(export_path)], "/rp lore import"), event,
    )
    bound = await runtime.handle_command(
        RPCommand(
            "lore", ["use", "Fallback Insertion Order Draw Order"],
            "/rp lore use Fallback Insertion Order Draw Order",
        ),
        event,
    )
    assert "Imported ST lorebook: Fallback Insertion Order Draw Order" in imported
    assert "lorebook bound" in bound

    imported_book = fresh.get_lorebook("Fallback Insertion Order Draw Order")
    assert imported_book is not None
    imported_entries = fresh.list_lorebook_entries(imported_book["id"])
    assert len(imported_entries) == 2
    imported_by_title = {entry["title"]: entry for entry in imported_entries}
    assert set(imported_by_title) == {"Alpha", "Zulu"}
    assert json.loads(imported_by_title["Alpha"]["keys_json"]) == ["moon"]
    assert json.loads(imported_by_title["Zulu"]["keys_json"]) == ["moon"]
    assert imported_by_title["Alpha"]["probability"] == 0.5
    assert imported_by_title["Zulu"]["probability"] == 0.5
    assert imported_by_title["Alpha"]["insertion_order"] == 20
    assert imported_by_title["Zulu"]["insertion_order"] == 10
    assert imported_by_title["Alpha"]["priority"] == 2
    assert imported_by_title["Zulu"]["priority"] == 2
    assert imported_by_title["Alpha"]["content"] == "Alpha lore."
    assert imported_by_title["Zulu"]["content"] == "Zulu lore."

    reopened_alpha_earlier = {
        "Alpha": "2026-05-23T00:00:00+00:00",
        "Zulu": "2026-05-23T00:00:01+00:00",
    }
    _set_lorebook_entry_created_at(fresh, imported_book["id"], reopened_alpha_earlier)
    reopened = TavernStore(db_path)
    book = reopened.get_lorebook("Fallback Insertion Order Draw Order")
    assert book is not None
    ordered = reopened.list_lorebook_entries(book["id"])
    assert len(ordered) == 2
    assert [entry["title"] for entry in ordered] == ["Zulu", "Alpha"]
    assert [entry["created_at"] for entry in ordered] == [
        reopened_alpha_earlier["Zulu"],
        reopened_alpha_earlier["Alpha"],
    ]
    assert [entry["insertion_order"] for entry in ordered] == [10, 20]
    assert [entry["priority"] for entry in ordered] == [2, 2]
    stored = {entry["title"]: entry for entry in ordered}
    assert json.loads(stored["Alpha"]["keys_json"]) == ["moon"]
    assert json.loads(stored["Zulu"]["keys_json"]) == ["moon"]
    assert stored["Alpha"]["probability"] == 0.5
    assert stored["Zulu"]["probability"] == 0.5
    assert stored["Alpha"]["content"] == "Alpha lore."
    assert stored["Zulu"]["content"] == "Zulu lore."
    reopened_snapshot = _canonical_json({
        "lorebook": book,
        "entries": ordered,
    })

    runtime = TavernRuntime(reopened)
    sequence = (0.1, 0.9)
    draws = {"count": 0, "index": 0}

    def sequenced_random(_self):
        if draws["index"] >= len(sequence):
            raise AssertionError("unexpected probability draw")
        value = sequence[draws["index"]]
        draws["index"] += 1
        draws["count"] += 1
        return value

    def reset_draws():
        draws["count"] = 0
        draws["index"] = 0

    monkeypatch.setattr(random.Random, "random", sequenced_random)
    session = reopened.get_active_session(session_key)
    assert session is not None
    from plugins.hermes_tavern.runtime_prompt_modules import session_lore_modules

    def assert_snapshots(active_store, active_snapshot):
        assert _canonical_json({
            "lorebook": store.get_lorebook(lorebook_id),
            "entries": store.list_lorebook_entries(lorebook_id),
        }) == source_snapshot
        assert _canonical_json({
            "lorebook": active_store.get_lorebook(book["id"]),
            "entries": active_store.list_lorebook_entries(book["id"]),
        }) == active_snapshot

    reset_draws()
    tested = await runtime.handle_command(
        RPCommand("lore", ["test", "moon"], "/rp lore test moon"), event,
    )
    lines = tested.splitlines()
    assert "Lorebook test: 1 matched, 1 excluded" in lines[0]
    actual = [
        line
        for line in lines
        if line.startswith("  + ") or line.startswith("  - ")
    ]
    assert actual == [
        "  + Zulu: key match: moon | position=before_char",
        "  - Alpha: probability miss (0.5) | position=before_char",
    ]
    assert draws["count"] == 2
    assert_snapshots(reopened, reopened_snapshot)

    reset_draws()
    modules = session_lore_modules(runtime, session, "moon", [])
    assert [(module.name, module.content) for module in modules] == [("lore:Zulu", "Zulu lore.")]
    assert draws["count"] == 2
    assert_snapshots(reopened, reopened_snapshot)


@pytest.mark.asyncio
async def test_lore_runtime_fallback_reimport_disabled_entry_skips_probability_draw(
    tmp_path, monkeypatch,
):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes_home"))
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store = TavernStore(tmp_path / "fallback-disabled-draw-order.sqlite3")
    store.start_session(session_key)
    lorebook_id = store.save_lorebook(ImportedLorebook(
        name="Fallback Disabled Draw Order",
        source="test",
        raw=["legacy"],
        entries=(
            ImportedLorebookEntry(
                id="first", title="First", content="First lore.", keys=("moon",),
                probability=0.5, insertion_order=10,
            ),
            ImportedLorebookEntry(
                id="off", title="Off", content="Disabled lore.", keys=("moon",),
                enabled=False, probability=0.5, insertion_order=20,
            ),
            ImportedLorebookEntry(
                id="second", title="Second", content="Second lore.", keys=("moon",),
                probability=0.5, insertion_order=30,
            ),
        ),
    ))
    lorebook_before = deepcopy(store.get_lorebook(lorebook_id))
    entries_before = deepcopy(store.list_lorebook_entries(lorebook_id))
    assert [entry["title"] for entry in entries_before] == ["First", "Off", "Second"]
    assert [entry["insertion_order"] for entry in entries_before] == [10, 20, 30]
    assert [entry["probability"] for entry in entries_before] == [0.5, 0.5, 0.5]
    assert [entry["enabled"] for entry in entries_before] == [1, 0, 1]
    assert entries_before[0]["priority"] == entries_before[1]["priority"] == entries_before[2]["priority"]

    exported = await TavernRuntime(store).handle_command(
        RPCommand("lore", ["export", lorebook_id], f"/rp lore export {lorebook_id}"), Event(),
    )
    export_path = _extract_export_path(exported)
    payload = json.loads(export_path.read_text(encoding="utf-8"))
    assert [entry["title"] for entry in payload["entries"]] == ["First", "Off", "Second"]
    assert [entry["insertion_order"] for entry in payload["entries"]] == [10, 20, 30]
    assert [entry["probability"] for entry in payload["entries"]] == [0.5, 0.5, 0.5]
    assert [entry["enabled"] for entry in payload["entries"]] == [True, False, True]
    assert deepcopy(store.get_lorebook(lorebook_id)) == lorebook_before
    assert deepcopy(store.list_lorebook_entries(lorebook_id)) == entries_before

    db_path = tmp_path / "reimport-disabled-draw-order.sqlite3"
    fresh = TavernStore(db_path)
    fresh.start_session(session_key)
    runtime = TavernRuntime(fresh)
    event = Event()
    imported = await runtime.handle_command(
        RPCommand("lore", ["import", str(export_path)], "/rp lore import"), event,
    )
    bound = await runtime.handle_command(
        RPCommand(
            "lore", ["use", "Fallback Disabled Draw Order"],
            "/rp lore use Fallback Disabled Draw Order",
        ),
        event,
    )
    assert "Imported ST lorebook: Fallback Disabled Draw Order" in imported
    assert "lorebook bound" in bound

    reopened = TavernStore(db_path)
    book = reopened.get_lorebook("Fallback Disabled Draw Order")
    assert book is not None
    ordered = reopened.list_lorebook_entries(book["id"])
    assert [entry["title"] for entry in ordered] == ["First", "Off", "Second"]
    assert [entry["insertion_order"] for entry in ordered] == [10, 20, 30]
    assert [entry["probability"] for entry in ordered] == [0.5, 0.5, 0.5]
    assert [entry["enabled"] for entry in ordered] == [1, 0, 1]

    runtime = TavernRuntime(reopened)
    sequence = (0.9, 0.1)
    draws = {"count": 0, "index": 0}

    def sequenced_random(_self):
        if draws["index"] >= len(sequence):
            raise AssertionError("unexpected probability draw")
        value = sequence[draws["index"]]
        draws["index"] += 1
        draws["count"] += 1
        return value

    def reset_draws():
        draws["count"] = 0
        draws["index"] = 0

    monkeypatch.setattr(random.Random, "random", sequenced_random)
    session = reopened.get_active_session(session_key)
    assert session is not None
    from plugins.hermes_tavern.runtime_prompt_modules import session_lore_modules

    reset_draws()
    tested = await runtime.handle_command(
        RPCommand("lore", ["test", "moon"], "/rp lore test moon"), event,
    )
    lines = tested.splitlines()
    assert "Lorebook test: 1 matched, 2 excluded" in lines[0]
    actual = [
        line
        for line in lines
        if line.startswith("  + ") or line.startswith("  - ")
    ]
    assert actual == [
        "  + Second: key match: moon | position=before_char",
        "  - First: probability miss (0.5) | position=before_char",
        "  - Off: disabled | position=before_char",
    ]
    assert draws["count"] == 2

    reset_draws()
    modules = session_lore_modules(runtime, session, "moon", [])
    assert [(module.name, module.content) for module in modules] == [("lore:Second", "Second lore.")]
    assert draws["count"] == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("message", "draws", "expected_draws", "header", "expected_lines", "expected_modules"),
    [
        (
            "moon",
            (0.1,),
            1,
            "Lorebook test: 1 matched, 1 excluded",
            [
                "  + Eligible: key match: moon | position=before_char",
                "  - Miss: no primary key match | position=before_char",
            ],
            [("lore:Eligible", "Eligible lore.")],
        ),
        (
            "moon",
            (0.9,),
            1,
            "Lorebook test: 0 matched, 2 excluded",
            [
                "  - Miss: no primary key match | position=before_char",
                "  - Eligible: probability miss (0.5) | position=before_char",
            ],
            [],
        ),
        (
            "stars",
            (),
            0,
            "Lorebook test: 0 matched, 2 excluded",
            [
                "  - Miss: no primary key match | position=before_char",
                "  - Eligible: no primary key match | position=before_char",
            ],
            [],
        ),
        (
            "sun",
            (0.1,),
            1,
            "Lorebook test: 1 matched, 1 excluded",
            [
                "  + Miss: key match: sun | position=before_char",
                "  - Eligible: no primary key match | position=before_char",
            ],
            [("lore:Miss", "Miss lore.")],
        ),
        (
            "sun",
            (0.9,),
            1,
            "Lorebook test: 0 matched, 2 excluded",
            [
                "  - Miss: probability miss (0.5) | position=before_char",
                "  - Eligible: no primary key match | position=before_char",
            ],
            [],
        ),
        (
            "moon sun",
            (0.1, 0.9),
            2,
            "Lorebook test: 1 matched, 1 excluded",
            [
                "  + Miss: key match: sun | position=before_char",
                "  - Eligible: probability miss (0.5) | position=before_char",
            ],
            [("lore:Miss", "Miss lore.")],
        ),
        (
            "moon sun",
            (0.9, 0.1),
            2,
            "Lorebook test: 1 matched, 1 excluded",
            [
                "  + Eligible: key match: moon | position=before_char",
                "  - Miss: probability miss (0.5) | position=before_char",
            ],
            [("lore:Eligible", "Eligible lore.")],
        ),
        (
            "moon sun",
            (0.5, 0.5),
            2,
            "Lorebook test: 2 matched, 0 excluded",
            [
                "  + Miss: key match: sun | position=before_char",
                "  + Eligible: key match: moon | position=before_char",
            ],
            [("lore:Miss", "Miss lore."), ("lore:Eligible", "Eligible lore.")],
        ),
        (
            "moon sun",
            (0.500001, 0.500001),
            2,
            "Lorebook test: 0 matched, 2 excluded",
            [
                "  - Miss: probability miss (0.5) | position=before_char",
                "  - Eligible: probability miss (0.5) | position=before_char",
            ],
            [],
        ),
    ],
    ids=[
        "hit", "miss", "all-primary-miss", "sun-hit", "sun-miss",
        "both-first-hit", "both-second-hit", "both-hit-at-threshold",
        "both-miss-above-threshold",
    ],
)
async def test_lore_runtime_fallback_reimport_primary_miss_skips_probability_draw(
    tmp_path, monkeypatch, message, draws, expected_draws, header, expected_lines, expected_modules,
):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes_home"))
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store = TavernStore(tmp_path / "fallback-primary-miss-draw.sqlite3")
    store.start_session(session_key)
    lorebook_id = store.save_lorebook(ImportedLorebook(
        name="Fallback Primary Miss Draw",
        source="test",
        raw=["legacy"],
        entries=(
            ImportedLorebookEntry(
                id="miss", title="Miss", content="Miss lore.", keys=("sun",),
                probability=0.5, insertion_order=10,
            ),
            ImportedLorebookEntry(
                id="eligible", title="Eligible", content="Eligible lore.", keys=("moon",),
                probability=0.5, insertion_order=20,
            ),
        ),
    ))
    lorebook_before = deepcopy(store.get_lorebook(lorebook_id))
    entries_before = deepcopy(store.list_lorebook_entries(lorebook_id))
    assert [entry["title"] for entry in entries_before] == ["Miss", "Eligible"]
    assert [json.loads(entry["keys_json"]) for entry in entries_before] == [["sun"], ["moon"]]
    assert [entry["insertion_order"] for entry in entries_before] == [10, 20]
    assert [entry["probability"] for entry in entries_before] == [0.5, 0.5]
    assert [entry["enabled"] for entry in entries_before] == [1, 1]
    assert entries_before[0]["priority"] == entries_before[1]["priority"]

    exported = await TavernRuntime(store).handle_command(
        RPCommand("lore", ["export", lorebook_id], f"/rp lore export {lorebook_id}"), Event(),
    )
    export_path = _extract_export_path(exported)
    payload = json.loads(export_path.read_text(encoding="utf-8"))
    assert [entry["title"] for entry in payload["entries"]] == ["Miss", "Eligible"]
    assert [entry["keys"] for entry in payload["entries"]] == [["sun"], ["moon"]]
    assert [entry["insertion_order"] for entry in payload["entries"]] == [10, 20]
    assert [entry["probability"] for entry in payload["entries"]] == [0.5, 0.5]
    assert [entry["enabled"] for entry in payload["entries"]] == [True, True]
    assert payload["entries"][0]["priority"] == payload["entries"][1]["priority"]
    assert deepcopy(store.get_lorebook(lorebook_id)) == lorebook_before
    assert deepcopy(store.list_lorebook_entries(lorebook_id)) == entries_before

    db_path = tmp_path / "reimport-primary-miss-draw.sqlite3"
    fresh = TavernStore(db_path)
    fresh.start_session(session_key)
    runtime = TavernRuntime(fresh)
    event = Event()
    imported = await runtime.handle_command(
        RPCommand("lore", ["import", str(export_path)], "/rp lore import"), event,
    )
    bound = await runtime.handle_command(
        RPCommand(
            "lore", ["use", "Fallback Primary Miss Draw"],
            "/rp lore use Fallback Primary Miss Draw",
        ),
        event,
    )
    assert "Imported ST lorebook: Fallback Primary Miss Draw" in imported
    assert "lorebook bound" in bound

    reopened = TavernStore(db_path)
    book = reopened.get_lorebook("Fallback Primary Miss Draw")
    assert book is not None
    ordered = reopened.list_lorebook_entries(book["id"])
    assert [entry["title"] for entry in ordered] == ["Miss", "Eligible"]
    assert [json.loads(entry["keys_json"]) for entry in ordered] == [["sun"], ["moon"]]
    assert [entry["insertion_order"] for entry in ordered] == [10, 20]
    assert [entry["probability"] for entry in ordered] == [0.5, 0.5]
    assert [entry["enabled"] for entry in ordered] == [1, 1]
    assert ordered[0]["priority"] == ordered[1]["priority"]

    runtime = TavernRuntime(reopened)
    draw_state = {"count": 0, "index": 0}

    def sequenced_draw(_self):
        if draw_state["index"] >= expected_draws or draw_state["index"] >= len(draws):
            raise AssertionError("unexpected probability draw")
        value = draws[draw_state["index"]]
        draw_state["index"] += 1
        draw_state["count"] += 1
        return value

    def reset_draws():
        draw_state["count"] = 0
        draw_state["index"] = 0

    monkeypatch.setattr(random.Random, "random", sequenced_draw)
    session = reopened.get_active_session(session_key)
    assert session is not None
    from plugins.hermes_tavern.runtime_prompt_modules import session_lore_modules

    reset_draws()
    tested = await runtime.handle_command(
        RPCommand("lore", ["test", message], f"/rp lore test {message}"), event,
    )
    lines = tested.splitlines()
    assert header in lines[0]
    actual = [
        line
        for line in lines
        if line.startswith("  + ") or line.startswith("  - ")
    ]
    assert actual == expected_lines
    assert draw_state["count"] == expected_draws

    reset_draws()
    modules = session_lore_modules(runtime, session, message, [])
    assert [(module.name, module.content) for module in modules] == expected_modules
    assert draw_state["count"] == expected_draws


@pytest.mark.asyncio
async def test_lore_runtime_fallback_reimport_rejected_regex_skips_probability_draw(
    tmp_path, monkeypatch,
):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes_home"))
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store = TavernStore(tmp_path / "fallback-rejected-regex-draw.sqlite3")
    store.start_session(session_key)
    lorebook_id = store.save_lorebook(ImportedLorebook(
        name="Fallback Rejected Regex Draw",
        source="test",
        raw=["legacy"],
        entries=(
            ImportedLorebookEntry(
                id="rejected", title="Rejected", content="Rejected lore.", keys=("(a+)+",),
                regex=True, probability=0.5, insertion_order=10,
            ),
            ImportedLorebookEntry(
                id="eligible", title="Eligible", content="Eligible lore.", keys=("moon",),
                regex=False, probability=0.5, insertion_order=20,
            ),
        ),
    ))
    lorebook_before = deepcopy(store.get_lorebook(lorebook_id))
    entries_before = deepcopy(store.list_lorebook_entries(lorebook_id))
    assert len(entries_before) == 2
    assert [entry["title"] for entry in entries_before] == ["Rejected", "Eligible"]
    assert [json.loads(entry["keys_json"]) for entry in entries_before] == [["(a+)+"], ["moon"]]
    assert [entry["regex"] for entry in entries_before] == [1, 0]
    assert [entry["insertion_order"] for entry in entries_before] == [10, 20]
    assert [entry["probability"] for entry in entries_before] == [0.5, 0.5]
    assert [entry["enabled"] for entry in entries_before] == [1, 1]
    assert entries_before[0]["priority"] == entries_before[1]["priority"]
    source_snapshot = _canonical_json({
        "lorebook": lorebook_before,
        "entries": entries_before,
    })

    exported = await TavernRuntime(store).handle_command(
        RPCommand("lore", ["export", lorebook_id], f"/rp lore export {lorebook_id}"), Event(),
    )
    export_path = _extract_export_path(exported)
    payload = json.loads(export_path.read_text(encoding="utf-8"))
    assert len(payload["entries"]) == 2
    assert [entry["title"] for entry in payload["entries"]] == ["Rejected", "Eligible"]
    assert [entry["keys"] for entry in payload["entries"]] == [["(a+)+"], ["moon"]]
    assert [entry["regex"] for entry in payload["entries"]] == [True, False]
    assert [entry["insertion_order"] for entry in payload["entries"]] == [10, 20]
    assert [entry["probability"] for entry in payload["entries"]] == [0.5, 0.5]
    assert [entry["enabled"] for entry in payload["entries"]] == [True, True]
    assert payload["entries"][0]["priority"] == payload["entries"][1]["priority"]
    assert deepcopy(store.get_lorebook(lorebook_id)) == lorebook_before
    assert deepcopy(store.list_lorebook_entries(lorebook_id)) == entries_before
    assert _canonical_json({
        "lorebook": store.get_lorebook(lorebook_id),
        "entries": store.list_lorebook_entries(lorebook_id),
    }) == source_snapshot

    db_path = tmp_path / "reimport-rejected-regex-draw.sqlite3"
    fresh = TavernStore(db_path)
    fresh.start_session(session_key)
    runtime = TavernRuntime(fresh)
    event = Event()
    imported = await runtime.handle_command(
        RPCommand("lore", ["import", str(export_path)], "/rp lore import"), event,
    )
    bound = await runtime.handle_command(
        RPCommand(
            "lore", ["use", "Fallback Rejected Regex Draw"],
            "/rp lore use Fallback Rejected Regex Draw",
        ),
        event,
    )
    assert "Imported ST lorebook: Fallback Rejected Regex Draw" in imported
    assert "lorebook bound" in bound

    reopened = TavernStore(db_path)
    book = reopened.get_lorebook("Fallback Rejected Regex Draw")
    assert book is not None
    ordered = reopened.list_lorebook_entries(book["id"])
    assert len(ordered) == 2
    assert [entry["title"] for entry in ordered] == ["Rejected", "Eligible"]
    assert [json.loads(entry["keys_json"]) for entry in ordered] == [["(a+)+"], ["moon"]]
    assert [entry["regex"] for entry in ordered] == [1, 0]
    assert [entry["insertion_order"] for entry in ordered] == [10, 20]
    assert [entry["probability"] for entry in ordered] == [0.5, 0.5]
    assert [entry["enabled"] for entry in ordered] == [1, 1]
    assert ordered[0]["priority"] == ordered[1]["priority"]

    runtime = TavernRuntime(reopened)
    draw_state = {"count": 0}

    def single_draw(_self):
        if draw_state["count"] >= 1:
            raise AssertionError("unexpected probability draw")
        draw_state["count"] += 1
        return 0.1

    def reset_draws():
        draw_state["count"] = 0

    monkeypatch.setattr(random.Random, "random", single_draw)
    session = reopened.get_active_session(session_key)
    assert session is not None
    from plugins.hermes_tavern.runtime_prompt_modules import session_lore_modules

    reset_draws()
    tested = await runtime.handle_command(
        RPCommand("lore", ["test", "aaa moon"], "/rp lore test aaa moon"), event,
    )
    lines = tested.splitlines()
    assert "Lorebook test: 1 matched, 1 excluded" in lines[0]
    actual = [
        line
        for line in lines
        if line.startswith("  + ") or line.startswith("  - ")
    ]
    assert actual == [
        "  + Eligible: key match: moon | position=before_char",
        "  - Rejected: regex rejected: nested quantifier | position=before_char",
    ]
    assert draw_state["count"] == 1

    reset_draws()
    modules = session_lore_modules(runtime, session, "aaa moon", [])
    assert [(module.name, module.content) for module in modules] == [
        ("lore:Eligible", "Eligible lore."),
    ]
    assert draw_state["count"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    (
        "slug",
        "lorebook_name",
        "entries",
        "message",
        "expected_titles",
        "expected_contents",
        "expected_secondary_keys",
        "expected_enabled",
        "expected_stored_enabled",
        "expected_source_logic",
        "expected_export_logic",
        "expected_diagnostics",
        "draws",
        "expect_probability_absent",
        "expected_output",
    ),
    [
        (
            "zero-probability-first",
            "Fallback Zero Probability First Draw",
            (
                ImportedLorebookEntry(
                    id="zero", title="Zero", content="Zero lore.", keys=("moon",),
                    enabled=True, regex=False, probability=0.0, insertion_order=10,
                ),
                ImportedLorebookEntry(
                    id="eligible", title="Eligible", content="Eligible lore.", keys=("moon",),
                    enabled=True, regex=False, probability=0.5, insertion_order=20,
                ),
            ),
            "moon",
            ["Zero", "Eligible"],
            ["Zero lore.", "Eligible lore."],
            [[], []],
            [True, True],
            [1, 1],
            [None, None],
            [0, 0],
            [
                "  + Eligible: key match: moon | position=before_char",
                "  - Zero: probability=0 | position=before_char",
            ],
            [0.1],
            True,
            None,
        ),
        (
            "disabled-first",
            "Fallback Disabled First Draw",
            (
                ImportedLorebookEntry(
                    id="disabled", title="Disabled", content="Disabled lore.", keys=("moon",),
                    enabled=False, regex=False, probability=0.5, insertion_order=10,
                ),
                ImportedLorebookEntry(
                    id="eligible", title="Eligible", content="Eligible lore.", keys=("moon",),
                    enabled=True, regex=False, probability=0.5, insertion_order=20,
                ),
            ),
            "moon",
            ["Disabled", "Eligible"],
            ["Disabled lore.", "Eligible lore."],
            [[], []],
            [False, True],
            [0, 1],
            [None, None],
            [0, 0],
            [
                "  + Eligible: key match: moon | position=before_char",
                "  - Disabled: disabled | position=before_char",
            ],
            [0.1],
            True,
            None,
        ),
        (
            "and-all-missing-secondary",
            "Fallback And All Missing Secondary Draw",
            (
                ImportedLorebookEntry(
                    id="rejected", title="Rejected", content="Rejected lore.", keys=("moon",),
                    secondary_keys=("night", "sky"), enabled=True, regex=False,
                    probability=0.5, insertion_order=10, raw={"selectiveLogic": 3},
                ),
                ImportedLorebookEntry(
                    id="eligible", title="Eligible", content="Eligible lore.", keys=("moon",),
                    enabled=True, regex=False, probability=0.5, insertion_order=20,
                ),
            ),
            "moon night",
            ["Rejected", "Eligible"],
            ["Rejected lore.", "Eligible lore."],
            [["night", "sky"], []],
            [True, True],
            [1, 1],
            [3, None],
            [3, 0],
            [
                "  + Eligible: key match: moon | position=before_char",
                "  - Rejected: secondary key filter miss (all) | selective-logic=all | position=before_char",
            ],
            [0.1],
            True,
            None,
        ),
        (
            "not-any-secondary-hit",
            "Fallback Not Any Secondary Hit Draw",
            (
                ImportedLorebookEntry(
                    id="rejected", title="Rejected", content="Rejected lore.", keys=("moon",),
                    secondary_keys=("night", "sky"), enabled=True, regex=False,
                    probability=0.5, insertion_order=10, raw={"selectiveLogic": 2},
                ),
                ImportedLorebookEntry(
                    id="eligible", title="Eligible", content="Eligible lore.", keys=("moon",),
                    enabled=True, regex=False, probability=0.5, insertion_order=20,
                ),
            ),
            "moon night",
            ["Rejected", "Eligible"],
            ["Rejected lore.", "Eligible lore."],
            [["night", "sky"], []],
            [True, True],
            [1, 1],
            [2, None],
            [2, 0],
            [
                "  + Eligible: key match: moon | position=before_char",
                "  - Rejected: secondary key filter miss (not any) | selective-logic=not-any | position=before_char",
            ],
            [0.1],
            True,
            None,
        ),
        (
            "and-any-secondary-miss",
            "Fallback And Any Secondary Miss Draw",
            (
                ImportedLorebookEntry(
                    id="rejected", title="Rejected", content="Rejected lore.", keys=("moon",),
                    secondary_keys=("night", "sky"), enabled=True, regex=False,
                    probability=0.5, insertion_order=10, raw={"selectiveLogic": 0},
                ),
                ImportedLorebookEntry(
                    id="eligible", title="Eligible", content="Eligible lore.", keys=("moon",),
                    enabled=True, regex=False, probability=0.5, insertion_order=20,
                ),
            ),
            "moon",
            ["Rejected", "Eligible"],
            ["Rejected lore.", "Eligible lore."],
            [["night", "sky"], []],
            [True, True],
            [1, 1],
            [0, None],
            [0, 0],
            [
                "  + Eligible: key match: moon | position=before_char",
                "  - Rejected: secondary key filter miss | selective-logic=any | position=before_char",
            ],
            [0.1],
            True,
            None,
        ),
        (
            "and-any-secondary-hit",
            "Fallback And Any Secondary Hit Draw",
            (
                ImportedLorebookEntry(
                    id="chance", title="Chance", content="Chance lore.", keys=("moon",),
                    secondary_keys=("night", "sky"), enabled=True, regex=False,
                    probability=0.5, insertion_order=10, raw={"selectiveLogic": 0},
                ),
                ImportedLorebookEntry(
                    id="eligible", title="Eligible", content="Eligible lore.", keys=("moon",),
                    enabled=True, regex=False, probability=0.5, insertion_order=20,
                ),
            ),
            "moon night",
            ["Chance", "Eligible"],
            ["Chance lore.", "Eligible lore."],
            [["night", "sky"], []],
            [True, True],
            [1, 1],
            [0, None],
            [0, 0],
            [
                "  + Eligible: key match: moon | position=before_char",
                "  - Chance: probability miss (0.5) | selective-logic=any | position=before_char",
            ],
            [0.9, 0.1],
            False,
            [
                "Lorebook test: 1 matched, 1 excluded, tokens: 3",
                "matched:",
                "  + Eligible: key match: moon | position=before_char",
                "excluded sample:",
                "  - Chance: probability miss (0.5) | selective-logic=any | position=before_char",
                "debug: /rp lore debug",
            ],
        ),
        (
            "not-any-secondary-miss",
            "Fallback Not Any Secondary Miss Draw",
            (
                ImportedLorebookEntry(
                    id="chance", title="Chance", content="Chance lore.", keys=("moon",),
                    secondary_keys=("night", "sky"), enabled=True, regex=False,
                    probability=0.5, insertion_order=10, raw={"selectiveLogic": 2},
                ),
                ImportedLorebookEntry(
                    id="eligible", title="Eligible", content="Eligible lore.", keys=("moon",),
                    enabled=True, regex=False, probability=0.5, insertion_order=20,
                ),
            ),
            "moon",
            ["Chance", "Eligible"],
            ["Chance lore.", "Eligible lore."],
            [["night", "sky"], []],
            [True, True],
            [1, 1],
            [2, None],
            [2, 0],
            [
                "  + Eligible: key match: moon | position=before_char",
                "  - Chance: probability miss (0.5) | selective-logic=not-any | position=before_char",
            ],
            [0.9, 0.1],
            False,
            [
                "Lorebook test: 1 matched, 1 excluded, tokens: 3",
                "matched:",
                "  + Eligible: key match: moon | position=before_char",
                "excluded sample:",
                "  - Chance: probability miss (0.5) | selective-logic=not-any | position=before_char",
                "debug: /rp lore debug",
            ],
        ),
        (
            "not-all-secondary-partial",
            "Fallback Not All Secondary Partial Draw",
            (
                ImportedLorebookEntry(
                    id="chance", title="Chance", content="Chance lore.", keys=("moon",),
                    secondary_keys=("night", "sky"), enabled=True, regex=False,
                    probability=0.5, insertion_order=10, raw={"selectiveLogic": 1},
                ),
                ImportedLorebookEntry(
                    id="eligible", title="Eligible", content="Eligible lore.", keys=("moon",),
                    enabled=True, regex=False, probability=0.5, insertion_order=20,
                ),
            ),
            "moon night",
            ["Chance", "Eligible"],
            ["Chance lore.", "Eligible lore."],
            [["night", "sky"], []],
            [True, True],
            [1, 1],
            [1, None],
            [1, 0],
            [
                "  + Eligible: key match: moon | position=before_char",
                "  - Chance: probability miss (0.5) | selective-logic=not-all | position=before_char",
            ],
            [0.9, 0.1],
            False,
            [
                "Lorebook test: 1 matched, 1 excluded, tokens: 3",
                "matched:",
                "  + Eligible: key match: moon | position=before_char",
                "excluded sample:",
                "  - Chance: probability miss (0.5) | selective-logic=not-all | position=before_char",
                "debug: /rp lore debug",
            ],
        ),
    ],
    ids=[
        "zero-probability-first",
        "disabled-first",
        "and-all-missing-secondary",
        "not-any-secondary-hit",
        "and-any-secondary-miss",
        "and-any-secondary-hit",
        "not-any-secondary-miss",
        "not-all-secondary-partial",
    ],
)
async def test_lore_runtime_fallback_reimport_skips_probability_draw(
    tmp_path,
    monkeypatch,
    slug,
    lorebook_name,
    entries,
    message,
    expected_titles,
    expected_contents,
    expected_secondary_keys,
    expected_enabled,
    expected_stored_enabled,
    expected_source_logic,
    expected_export_logic,
    expected_diagnostics,
    draws,
    expect_probability_absent,
    expected_output,
):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes_home"))
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store = TavernStore(tmp_path / f"fallback-{slug}-draw.sqlite3")
    store.start_session(session_key)
    expected_probabilities = [entry.probability for entry in entries]
    lorebook_id = store.save_lorebook(ImportedLorebook(
        name=lorebook_name,
        source="test",
        raw=["legacy"],
        entries=entries,
    ))
    lorebook_before = deepcopy(store.get_lorebook(lorebook_id))
    entries_before = deepcopy(store.list_lorebook_entries(lorebook_id))
    assert len(entries_before) == 2
    assert [entry["title"] for entry in entries_before] == expected_titles
    assert [entry["content"] for entry in entries_before] == expected_contents
    assert [json.loads(entry["keys_json"]) for entry in entries_before] == [["moon"], ["moon"]]
    assert [json.loads(entry["secondary_keys_json"]) for entry in entries_before] == expected_secondary_keys
    assert [entry["regex"] for entry in entries_before] == [0, 0]
    assert [entry["enabled"] for entry in entries_before] == expected_stored_enabled
    assert [entry["insertion_order"] for entry in entries_before] == [10, 20]
    assert [entry["probability"] for entry in entries_before] == expected_probabilities
    assert entries_before[0]["priority"] == entries_before[1]["priority"]
    for entry, expected_logic in zip(entries_before, expected_source_logic):
        raw = json.loads(entry["raw_json"])
        if expected_logic is None:
            assert "selectiveLogic" not in raw
        else:
            assert type(raw["selectiveLogic"]) is int and raw["selectiveLogic"] == expected_logic
    source_snapshot = _canonical_json({
        "lorebook": lorebook_before,
        "entries": entries_before,
    })

    exported = await TavernRuntime(store).handle_command(
        RPCommand("lore", ["export", lorebook_id], f"/rp lore export {lorebook_id}"), Event(),
    )
    export_path = _extract_export_path(exported)
    payload = json.loads(export_path.read_text(encoding="utf-8"))
    assert len(payload["entries"]) == 2
    assert [entry["title"] for entry in payload["entries"]] == expected_titles
    assert [entry["content"] for entry in payload["entries"]] == expected_contents
    assert [entry["keys"] for entry in payload["entries"]] == [["moon"], ["moon"]]
    assert [entry["secondary_keys"] for entry in payload["entries"]] == expected_secondary_keys
    assert [entry["regex"] for entry in payload["entries"]] == [False, False]
    assert [entry["enabled"] for entry in payload["entries"]] == expected_enabled
    assert [entry["insertion_order"] for entry in payload["entries"]] == [10, 20]
    assert [entry["probability"] for entry in payload["entries"]] == expected_probabilities
    assert payload["entries"][0]["priority"] == payload["entries"][1]["priority"]
    for entry, expected_logic in zip(payload["entries"], expected_export_logic):
        exported_logic = entry["selectiveLogic"]
        assert type(exported_logic) is int and exported_logic == expected_logic
    assert deepcopy(store.get_lorebook(lorebook_id)) == lorebook_before
    assert deepcopy(store.list_lorebook_entries(lorebook_id)) == entries_before
    assert _canonical_json({
        "lorebook": store.get_lorebook(lorebook_id),
        "entries": store.list_lorebook_entries(lorebook_id),
    }) == source_snapshot

    db_path = tmp_path / f"reimport-{slug}-draw.sqlite3"
    fresh = TavernStore(db_path)
    fresh.start_session(session_key)
    runtime = TavernRuntime(fresh)
    event = Event()
    imported = await runtime.handle_command(
        RPCommand("lore", ["import", str(export_path)], "/rp lore import"), event,
    )
    bound = await runtime.handle_command(
        RPCommand(
            "lore", ["use", lorebook_name],
            f"/rp lore use {lorebook_name}",
        ),
        event,
    )
    assert f"Imported ST lorebook: {lorebook_name}" in imported
    assert "lorebook bound" in bound

    reopened = TavernStore(db_path)
    book = reopened.get_lorebook(lorebook_name)
    assert book is not None
    ordered = reopened.list_lorebook_entries(book["id"])
    assert len(ordered) == 2
    assert [entry["title"] for entry in ordered] == expected_titles
    assert [entry["content"] for entry in ordered] == expected_contents
    assert [json.loads(entry["keys_json"]) for entry in ordered] == [["moon"], ["moon"]]
    assert [json.loads(entry["secondary_keys_json"]) for entry in ordered] == expected_secondary_keys
    assert [entry["regex"] for entry in ordered] == [0, 0]
    assert [entry["enabled"] for entry in ordered] == expected_stored_enabled
    assert [entry["insertion_order"] for entry in ordered] == [10, 20]
    assert [entry["probability"] for entry in ordered] == expected_probabilities
    assert ordered[0]["priority"] == ordered[1]["priority"]
    for entry, expected_logic in zip(ordered, expected_export_logic):
        stored_logic = json.loads(entry["raw_json"])["selectiveLogic"]
        assert type(stored_logic) is int and stored_logic == expected_logic
    reopened_snapshot = _canonical_json({
        "lorebook": book,
        "entries": ordered,
    })

    runtime = TavernRuntime(reopened)
    draw_state = {"consumed": []}

    def sequenced_draw(_self):
        if len(draw_state["consumed"]) >= len(draws):
            raise AssertionError("unexpected probability draw")
        value = draws[len(draw_state["consumed"])]
        draw_state["consumed"].append(value)
        return value

    def reset_draws():
        draw_state["consumed"] = []

    monkeypatch.setattr(random.Random, "random", sequenced_draw)
    session = reopened.get_active_session(session_key)
    assert session is not None
    assert session.get("lorebook_id") == book["id"]
    from plugins.hermes_tavern.runtime_prompt_modules import session_lore_modules

    reset_draws()
    tested = await runtime.handle_command(
        RPCommand("lore", ["test", *message.split()], f"/rp lore test {message}"), event,
    )
    lines = tested.splitlines()
    if expected_output is None:
        assert "Lorebook test: 1 matched, 1 excluded" in lines[0]
    else:
        assert lines == expected_output
    actual = [
        line
        for line in lines
        if line.startswith("  + ") or line.startswith("  - ")
    ]
    assert actual == expected_diagnostics
    if expect_probability_absent:
        assert "probability miss" not in tested
    assert draw_state["consumed"] == draws
    assert _canonical_json({
        "lorebook": reopened.get_lorebook(book["id"]),
        "entries": reopened.list_lorebook_entries(book["id"]),
    }) == reopened_snapshot

    reset_draws()
    modules = session_lore_modules(runtime, session, message, [])
    assert [(module.name, module.content) for module in modules] == [
        ("lore:Eligible", "Eligible lore."),
    ]
    assert draw_state["consumed"] == draws
    assert _canonical_json({
        "lorebook": reopened.get_lorebook(book["id"]),
        "entries": reopened.list_lorebook_entries(book["id"]),
    }) == reopened_snapshot


@pytest.mark.asyncio
async def test_lore_runtime_fallback_reimport_certain_entry_skips_probability_draw(
    tmp_path, monkeypatch,
):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes_home"))
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store = TavernStore(tmp_path / "fallback-certain-draw.sqlite3")
    store.start_session(session_key)
    lorebook_id = store.save_lorebook(ImportedLorebook(
        name="Fallback Certain Draw",
        source="test",
        raw=["legacy"],
        entries=(
            ImportedLorebookEntry(
                id="first", title="First", content="First lore.", keys=("moon",),
                probability=0.5, insertion_order=10,
            ),
            ImportedLorebookEntry(
                id="certain", title="Certain", content="Certain lore.", keys=("moon",),
                probability=1.0, insertion_order=20,
            ),
            ImportedLorebookEntry(
                id="last", title="Last", content="Last lore.", keys=("moon",),
                probability=0.5, insertion_order=30,
            ),
        ),
    ))
    lorebook_before = deepcopy(store.get_lorebook(lorebook_id))
    entries_before = deepcopy(store.list_lorebook_entries(lorebook_id))
    assert [entry["title"] for entry in entries_before] == ["First", "Certain", "Last"]
    assert [entry["insertion_order"] for entry in entries_before] == [10, 20, 30]
    assert [entry["probability"] for entry in entries_before] == [0.5, 1.0, 0.5]
    assert [entry["enabled"] for entry in entries_before] == [1, 1, 1]
    assert entries_before[0]["priority"] == entries_before[1]["priority"] == entries_before[2]["priority"]
    source_snapshot = _canonical_json({
        "lorebook": lorebook_before,
        "entries": entries_before,
    })

    exported = await TavernRuntime(store).handle_command(
        RPCommand("lore", ["export", lorebook_id], f"/rp lore export {lorebook_id}"), Event(),
    )
    export_path = _extract_export_path(exported)
    payload = json.loads(export_path.read_text(encoding="utf-8"))
    assert [entry["title"] for entry in payload["entries"]] == ["First", "Certain", "Last"]
    assert [entry["insertion_order"] for entry in payload["entries"]] == [10, 20, 30]
    assert [entry["probability"] for entry in payload["entries"]] == [0.5, 1.0, 0.5]
    assert [entry["enabled"] for entry in payload["entries"]] == [True, True, True]
    assert deepcopy(store.get_lorebook(lorebook_id)) == lorebook_before
    assert deepcopy(store.list_lorebook_entries(lorebook_id)) == entries_before
    assert _canonical_json({
        "lorebook": store.get_lorebook(lorebook_id),
        "entries": store.list_lorebook_entries(lorebook_id),
    }) == source_snapshot

    db_path = tmp_path / "reimport-certain-draw.sqlite3"
    fresh = TavernStore(db_path)
    fresh.start_session(session_key)
    runtime = TavernRuntime(fresh)
    event = Event()
    imported = await runtime.handle_command(
        RPCommand("lore", ["import", str(export_path)], "/rp lore import"), event,
    )
    bound = await runtime.handle_command(
        RPCommand(
            "lore", ["use", "Fallback Certain Draw"],
            "/rp lore use Fallback Certain Draw",
        ),
        event,
    )
    assert "Imported ST lorebook: Fallback Certain Draw" in imported
    assert "lorebook bound" in bound

    reopened = TavernStore(db_path)
    book = reopened.get_lorebook("Fallback Certain Draw")
    assert book is not None
    ordered = reopened.list_lorebook_entries(book["id"])
    assert [entry["title"] for entry in ordered] == ["First", "Certain", "Last"]
    assert [entry["insertion_order"] for entry in ordered] == [10, 20, 30]
    assert [entry["probability"] for entry in ordered] == [0.5, 1.0, 0.5]
    assert [entry["enabled"] for entry in ordered] == [1, 1, 1]
    assert ordered[0]["priority"] == ordered[1]["priority"] == ordered[2]["priority"]
    reopened_snapshot = _canonical_json({
        "lorebook": book,
        "entries": ordered,
    })

    runtime = TavernRuntime(reopened)
    sequence = (0.1, 0.9)
    draws = {"count": 0, "index": 0}

    def sequenced_random(_self):
        if draws["index"] >= len(sequence):
            raise AssertionError("unexpected probability draw")
        value = sequence[draws["index"]]
        draws["index"] += 1
        draws["count"] += 1
        return value

    def reset_draws():
        draws["count"] = 0
        draws["index"] = 0

    monkeypatch.setattr(random.Random, "random", sequenced_random)
    session = reopened.get_active_session(session_key)
    assert session is not None
    assert session.get("lorebook_id") == book["id"]
    from plugins.hermes_tavern.runtime_prompt_modules import session_lore_modules

    def assert_snapshots():
        assert _canonical_json({
            "lorebook": store.get_lorebook(lorebook_id),
            "entries": store.list_lorebook_entries(lorebook_id),
        }) == source_snapshot
        assert _canonical_json({
            "lorebook": reopened.get_lorebook(book["id"]),
            "entries": reopened.list_lorebook_entries(book["id"]),
        }) == reopened_snapshot

    reset_draws()
    tested = await runtime.handle_command(
        RPCommand("lore", ["test", "moon"], "/rp lore test moon"), event,
    )
    lines = tested.splitlines()
    assert "Lorebook test: 2 matched, 1 excluded" in lines[0]
    actual = [
        line
        for line in lines
        if line.startswith("  + ") or line.startswith("  - ")
    ]
    assert actual == [
        "  + First: key match: moon | position=before_char",
        "  + Certain: key match: moon | position=before_char",
        "  - Last: probability miss (0.5) | position=before_char",
    ]
    assert draws["count"] == 2
    assert_snapshots()

    reset_draws()
    modules = session_lore_modules(runtime, session, "moon", [])
    assert [(module.name, module.content) for module in modules] == [
        ("lore:First", "First lore."),
        ("lore:Certain", "Certain lore."),
    ]
    assert draws["count"] == 2
    assert_snapshots()


@pytest.mark.asyncio
async def test_lore_runtime_fallback_round_trips_disabled_probability(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes_home"))
    store = TavernStore(tmp_path / "rolls.sqlite3")
    lorebook_id = store.save_lorebook(ImportedLorebook(
        name="Probability Rolls",
        source="test",
        raw=["legacy"],
        entries=tuple(
            ImportedLorebookEntry(
                id=str(index), title=title, content=f"{title} lore.",
                keys=("moon",), probability=0.0, raw=raw,
            )
            for index, (title, raw) in enumerate([
                ("Disabled", {"useProbability": False}),
                ("Active", {"useProbability": True}),
                ("Default", {}),
                ("String false", {"useProbability": "false"}),
            ])
        ),
    ))

    rows = store.list_lorebook_entries(lorebook_id)
    assert [match.title for match in match_lorebook_entries(rows, "moon").matches] == ["Disabled"]
    exported = await TavernRuntime(store).handle_command(
        RPCommand("lore", ["export", lorebook_id], f"/rp lore export {lorebook_id}"), Event(),
    )
    export_path = _extract_export_path(exported)
    reread_store = TavernStore(tmp_path / "reread.sqlite3")
    imported = await TavernRuntime(reread_store).handle_command(
        RPCommand("lore", ["import", str(export_path)], "/rp lore import"), Event(),
    )
    assert "Imported ST lorebook: Probability Rolls" in imported
    reread_rows = reread_store.list_lorebook_entries(reread_store.get_lorebook("last")["id"])
    assert [match.title for match in match_lorebook_entries(reread_rows, "moon").matches] == ["Disabled"]

    entries = {entry["title"]: entry for entry in json.loads(export_path.read_text(encoding="utf-8"))["entries"]}
    assert {title: entry["probability"] for title, entry in entries.items()} == {
        "Disabled": 0.0, "Active": 0.0, "Default": 0.0, "String false": 0.0,
    }
    assert {title for title, entry in entries.items() if "useProbability" in entry} == {"Disabled"}
    assert entries["Disabled"]["useProbability"] is False


@pytest.mark.asyncio
async def test_lore_runtime_export_preserves_unknown_flag_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes_home"))
    store = TavernStore(tmp_path / "tavern.sqlite3")
    runtime = TavernRuntime(store)
    lorebook_id = store.save_lorebook(
        ImportedLorebook(
            name="LegacyFlags",
            source="test",
            raw=["legacy"],
            entries=(ImportedLorebookEntry(id="entry", title="Entry", content="Content", keys=("moon",)),),
            id="legacy-unknown-flags",
        )
    )
    with store.connect() as conn:
        conn.execute(
            "UPDATE lorebook_entries SET enabled = ?, constant = ?, regex = ? WHERE lorebook_id = ?",
            ("unknown", "unknown", "unknown", lorebook_id),
        )

    response = await runtime.handle_command(
        RPCommand("lore", ["export", lorebook_id], f"/rp lore export {lorebook_id}"), Event()
    )
    entry = json.loads(_extract_export_path(response).read_text(encoding="utf-8"))["entries"][0]

    assert entry["enabled"] is False
    assert entry["constant"] is False
    assert entry["regex"] is False


@pytest.mark.asyncio
async def test_lore_runtime_normalizes_legacy_false_flags_in_status_output(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store.start_session(session_key)
    runtime = TavernRuntime(store)
    lorebook_id = store.save_lorebook(
        ImportedLorebook(
            name="LegacyFlags",
            source="test",
            raw={"name": "LegacyFlags"},
            entries=(
                ImportedLorebookEntry(
                    id="entry",
                    title="Legacy entry",
                    content="Legacy content",
                    keys=("moon",),
                ),
            ),
            id="legacy-flags",
        )
    )
    with store.connect() as conn:
        conn.execute(
            "UPDATE lorebook_entries SET enabled = ?, constant = ?, regex = ? WHERE lorebook_id = ?",
            ("false", "false", "false", lorebook_id),
        )

    bound = await runtime.handle_command(
        RPCommand("lore", ["use", lorebook_id], f"/rp lore use {lorebook_id}"), Event()
    )
    inspected = await runtime.handle_command(
        RPCommand("lore", ["inspect", lorebook_id], f"/rp lore inspect {lorebook_id}"), Event()
    )
    debugged = await runtime.handle_command(RPCommand("lore", ["debug"], "/rp lore debug"), Event())
    tested = await runtime.handle_command(RPCommand("lore", ["test", "moon"], "/rp lore test moon"), Event())

    assert "enabled entries: 0" in bound
    assert "entries: 1 total, 0 enabled, 0 constant, 0 regex" in inspected
    assert "Legacy entry [disabled]: keys=[moon]" in inspected
    assert "Legacy entry: disabled, keys=['moon']" in debugged
    assert "Lorebook test: 0 matched, 1 excluded, tokens: 0" in tested
    assert "  - Legacy entry: disabled | position=before_char" in tested.splitlines()


@pytest.mark.asyncio
async def test_lore_runtime_rejects_nested_quantifier_without_crash(tmp_path):
    path = tmp_path / "atlas.json"
    path.write_text(json.dumps({
        "name": "Atlas",
        "entries": [{"comment": "Nested", "content": "Nested lore", "keys": ["(a+)+"], "regex": True}],
    }), encoding="utf-8")
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.start_session("telegram:chat:chat-1:thread:main:user:user-1")
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("lore", ["import", str(path)], "/rp lore import"), Event())
    await runtime.handle_command(RPCommand("lore", ["use", "Atlas"], "/rp lore use Atlas"), Event())
    tested = await runtime.handle_command(RPCommand("lore", ["test", "aaa"], "/rp lore test aaa"), Event())

    assert "regex rejected: nested quantifier" in tested
    assert " | position=before_char" in tested
    assert "Nested lore" not in tested


@pytest.mark.asyncio
async def test_lore_runtime_inspect_and_debug_tolerate_bad_key_json(tmp_path):
    """Inspect and debug keep a healthy entry when stored key JSON is unusable."""
    store = TavernStore(tmp_path / "tavern.sqlite3")
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store.start_session(session_key)
    runtime = TavernRuntime(store)
    lorebook = ImportedLorebook(
        name="KeyGuard",
        source="test",
        raw={"name": "KeyGuard"},
        entries=(
            ImportedLorebookEntry(
                id="OverLimitSecondary",
                title="OverLimitSecondary",
                content="OverLimitSecondary content",
                keys=("over-limit-key",),
                enabled=False,
                regex=False,
                insertion_order=-1,
            ),
            ImportedLorebookEntry(
                id="HealthyMoon",
                title="HealthyMoon",
                content="HealthyMoon content",
                keys=("HealthyMoon",),
            ),
            ImportedLorebookEntry(
                id="MalformedKeys",
                title="MalformedKeys",
                content="MalformedKeys content",
                keys=("malformed-key",),
                secondary_keys=("malformed-secondary",),
            ),
            ImportedLorebookEntry(
                id="NonArrayKeys",
                title="NonArrayKeys",
                content="NonArrayKeys content",
                keys=("nonarray-key",),
                secondary_keys=("nonarray-secondary",),
            ),
            ImportedLorebookEntry(
                id="DeepPrimaryKeys",
                title="DeepPrimaryKeys",
                content="DeepPrimaryKeys content",
                keys=("deep-primary-key",),
            ),
            ImportedLorebookEntry(
                id="DeepSecondaryKeys",
                title="DeepSecondaryKeys",
                content="DeepSecondaryKeys content",
                keys=("valid-primary-key",),
                secondary_keys=("deep-secondary-key",),
            ),
        ),
        id="key-guard",
    )
    lorebook_id = store.save_lorebook(lorebook)
    depth = sys.getrecursionlimit() + 100
    deep_keys = "[" * depth + '"deep-key"' + "]" * depth
    with store.connect() as conn:
        healthy = conn.execute(
            "UPDATE lorebook_entries SET keys_json = ?, secondary_keys_json = ? WHERE lorebook_id = ? AND title = ?",
            (
                json.dumps(["", "  ", "\t", "HealthyMoon"]),
                json.dumps([" ", "tide", "\t"]),
                lorebook_id,
                "HealthyMoon",
            ),
        )
        assert healthy.rowcount == 1
        malformed = conn.execute(
            "UPDATE lorebook_entries SET keys_json = ?, secondary_keys_json = ? WHERE lorebook_id = ? AND keys_json LIKE ?",
            ("{malformed", "[malformed-secondary", lorebook_id, "%malformed-key%"),
        )
        nonarray = conn.execute(
            "UPDATE lorebook_entries SET keys_json = ?, secondary_keys_json = ? WHERE lorebook_id = ? AND keys_json LIKE ?",
            ('{"ok":true}', '"nonarray-token"', lorebook_id, "%nonarray-key%"),
        )
        deep_primary = conn.execute(
            "UPDATE lorebook_entries SET keys_json = ? WHERE lorebook_id = ? AND title = ?",
            (deep_keys, lorebook_id, "DeepPrimaryKeys"),
        )
        deep_secondary = conn.execute(
            "UPDATE lorebook_entries SET secondary_keys_json = ? WHERE lorebook_id = ? AND title = ?",
            (deep_keys, lorebook_id, "DeepSecondaryKeys"),
        )
        # 4301 个 9 超过默认整数字符串上限，解码会抛出普通 ValueError。
        over_limit_secondary = "[" + "9" * 4301 + "]"
        over_limit = conn.execute(
            "UPDATE lorebook_entries SET secondary_keys_json = ? WHERE lorebook_id = ? AND title = ?",
            (over_limit_secondary, lorebook_id, "OverLimitSecondary"),
        )
        assert malformed.rowcount == 1
        assert nonarray.rowcount == 1
        assert deep_primary.rowcount == 1
        assert deep_secondary.rowcount == 1
        assert over_limit.rowcount == 1
    store.set_session_lorebook(session_key, lorebook_id)

    original_digit_limit = sys.get_int_max_str_digits()
    sys.set_int_max_str_digits(4300)
    try:
        inspected = await runtime.handle_command(
            RPCommand("lore", ["inspect", lorebook_id, "20"], f"/rp lore inspect {lorebook_id} 20"),
            Event(),
        )
        debug = await runtime.handle_command(RPCommand("lore", ["debug"], "/rp lore debug"), Event())
    finally:
        sys.set_int_max_str_digits(original_digit_limit)

    assert "HealthyMoon [enabled, secondary=1, selective-logic=any]: keys=[HealthyMoon]" in inspected
    assert "OverLimitSecondary [disabled]: keys=[over-limit-key]" in inspected
    debug_lines = debug.splitlines()
    assert "  - OverLimitSecondary: disabled, keys=['over-limit-key'], order=-1, position=before_char" in debug_lines
    assert "  - HealthyMoon: enabled, keys=['HealthyMoon'], secondary=1, selective-logic=any, secondary-keys=['tide'], order=0, position=before_char" in debug_lines
    over_limit_line = next(line for line in debug_lines if "OverLimitSecondary" in line)
    assert "invalid key nesting" not in over_limit_line
    assert "regex rejected" not in over_limit_line
    assert "[Hermes Tavern: internal error]" not in debug
    assert debug.count("secondary=") == 1
    assert "Traceback" not in inspected
    assert "Traceback" not in debug
    assert inspected.count("secondary=") == 1
    entries = store.list_lorebook_entries(lorebook_id)
    assert not match_lorebook_entries(entries, "HealthyMoon").matches
    assert [entry.title for entry in match_lorebook_entries(entries, "HealthyMoon tide").matches] == ["HealthyMoon"]
    for title in ("MalformedKeys", "NonArrayKeys", "DeepPrimaryKeys"):
        assert f"{title} [enabled]: keys=[none]" in inspected
        assert f"{title}: enabled, keys=[]" in debug
    assert "DeepSecondaryKeys [enabled, selective-logic=any, invalid key nesting]: keys=[valid-primary-key]" in inspected
    deep_secondary_line = next(line for line in debug_lines if "DeepSecondaryKeys" in line)
    assert deep_secondary_line == (
        "  - DeepSecondaryKeys: enabled, keys=['valid-primary-key'], selective-logic=any, "
        "order=0, position=before_char, invalid key nesting"
    )
    assert "deep-secondary-key" not in deep_secondary_line
    assert "secondary-keys=" not in deep_secondary_line


@pytest.mark.asyncio
async def test_lore_runtime_displays_legacy_encoded_key_arrays(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store.start_session(session_key)
    runtime = TavernRuntime(store)
    lorebook_id = store.save_lorebook(
        ImportedLorebook(
            name="Encoded Keys",
            source="test",
            raw={"name": "Encoded Keys"},
            entries=(ImportedLorebookEntry(id="encoded", title="Moon", content="Moon lore", keys=("moon",)),),
            id="encoded-keys",
        )
    )
    with store.connect() as conn:
        updated = conn.execute(
            "UPDATE lorebook_entries SET keys_json = ?, secondary_keys_json = ? WHERE lorebook_id = ?",
            (json.dumps(json.dumps([" ", "moon"])), json.dumps(json.dumps(["tide", "\t"])), lorebook_id),
        )
        assert updated.rowcount == 1
    store.set_session_lorebook(session_key, lorebook_id)

    inspected = await runtime.handle_command(
        RPCommand("lore", ["inspect", lorebook_id], "/rp lore inspect"), Event(),
    )
    debugged = await runtime.handle_command(RPCommand("lore", ["debug"], "/rp lore debug"), Event())

    assert "Moon [enabled, secondary=1, selective-logic=any]: keys=[moon]" in inspected
    assert "  - Moon: enabled, keys=['moon'], secondary=1, selective-logic=any, secondary-keys=['tide'], order=0, position=before_char" in debugged.splitlines()
    entries = store.list_lorebook_entries(lorebook_id)
    assert not match_lorebook_entries(entries, "moon").matches
    assert [entry.title for entry in match_lorebook_entries(entries, "moon tide").matches] == ["Moon"]


@pytest.mark.asyncio
async def test_lore_runtime_inspect_handles_numeric_refs_pagination_and_invalid_decimals(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    runtime = TavernRuntime(store)
    numeric_name_id = store.save_lorebook(
        ImportedLorebook(
            name="Archive ²",
            source="test",
            raw={"name": "Archive ²"},
            entries=(ImportedLorebookEntry(id="numeric-ref", title="Numeric reference", content="content", keys=("ref",)),),
            id="numeric-reference",
        ),
    )
    paged_id = store.save_lorebook(
        ImportedLorebook(
            name="Paged",
            source="test",
            raw={"name": "Paged"},
            entries=tuple(
                ImportedLorebookEntry(id=f"entry-{index}", title=f"Entry {index}", content="content", keys=("page",))
                for index in range(1, 4)
            ),
            id="paged-reference",
        ),
    )

    numeric_name = await runtime.handle_command(
        RPCommand("lore", ["inspect", "Archive", "²"], "/rp lore inspect Archive ²"), Event()
    )
    unicode_decimal_page = await runtime.handle_command(
        RPCommand("lore", ["inspect", paged_id, "٢", "٢"], f"/rp lore inspect {paged_id} ٢ ٢"), Event()
    )
    clamped_page = await runtime.handle_command(
        RPCommand("lore", ["inspect", paged_id, "99", "99"], f"/rp lore inspect {paged_id} 99 99"), Event()
    )
    digit_limit = sys.int_info.str_digits_check_threshold
    too_long_decimal = "9" * (digit_limit + 1)
    original_digit_limit = sys.get_int_max_str_digits()
    sys.set_int_max_str_digits(digit_limit)
    try:
        invalid_limit = await runtime.handle_command(
            RPCommand("lore", ["inspect", paged_id, too_long_decimal], "/rp lore inspect"), Event()
        )
        invalid_page = await runtime.handle_command(
            RPCommand("lore", ["inspect", paged_id, "1", too_long_decimal], "/rp lore inspect"), Event()
        )
    finally:
        sys.set_int_max_str_digits(original_digit_limit)

    assert numeric_name_id == "numeric-reference"
    assert "Lorebook: Archive ²" in numeric_name
    assert "showing entries 3-3 of 3 (page 2/2)" in unicode_decimal_page
    assert "showing entries 1-3 of 3 (page 1/1)" in clamped_page
    assert invalid_limit == "Usage: /rp lore inspect <lorebook> [limit] [page]"
    assert invalid_page == "Usage: /rp lore inspect <lorebook> [limit] [page]"


@pytest.mark.asyncio
async def test_lore_runtime_inspect_paginates_decimal_only_names(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    runtime = TavernRuntime(store)
    lorebook_id = store.save_lorebook(
        ImportedLorebook(
            name="1984",
            source="test",
            raw={"name": "1984"},
            entries=tuple(
                ImportedLorebookEntry(id=f"entry-{index}", title=f"Entry {index}", content="content", keys=("page",))
                for index in range(1, 4)
            ),
            id="decimal-name",
        ),
    )

    async def inspect(*args):
        return await runtime.handle_command(
            RPCommand("lore", ["inspect", *args], "/rp lore inspect " + " ".join(args)), Event()
        )

    assert "showing entries 1-3 of 3 (page 1/1)" in await inspect("1984")
    first_page = await inspect("1984", "2")
    assert "Lorebook: 1984" in first_page
    assert "showing entries 1-2 of 3 (page 1/2)" in first_page
    assert f"next: /rp lore inspect {lorebook_id[:8]} 2 2" in first_page
    assert "Entry 3" not in first_page
    second_page = await inspect("1984", "2", "2")
    assert "showing entries 3-3 of 3 (page 2/2)" in second_page
    assert "Entry 3" in second_page


@pytest.mark.asyncio
async def test_lore_runtime_inspect_hides_legacy_blob_content_preview(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    runtime = TavernRuntime(store)
    lorebook_id = store.save_lorebook(
        ImportedLorebook(
            name="BlobPreview",
            source="legacy",
            raw={"name": "BlobPreview"},
            entries=(
                ImportedLorebookEntry(
                    id="blob-entry",
                    title="Blob entry",
                    content="Text that will be replaced by a legacy blob.",
                    keys=("blob",),
                ),
                ImportedLorebookEntry(
                    id="text-entry",
                    title="Text entry",
                    content="Valid preview text",
                    keys=("text",),
                ),
            ),
            id="blob-preview",
        )
    )
    with store.connect() as conn:
        updated = conn.execute(
            "UPDATE lorebook_entries SET content = ? WHERE lorebook_id = ? AND id = ?",
            (b"\x80legacy-preview", lorebook_id, f"{lorebook_id}:blob-entry"),
        )
        assert updated.rowcount == 1

    inspected = await runtime.handle_command(
        RPCommand("lore", ["inspect", lorebook_id], f"/rp lore inspect {lorebook_id}"), Event()
    )

    assert "Blob entry [enabled]: keys=[blob] — " in inspected
    assert "b'\\x80legacy-preview'" not in inspected
    assert "Text entry [enabled]: keys=[text] — Valid preview text" in inspected


@pytest.mark.asyncio
async def test_lore_runtime_inspect_numeric_suffix_prefers_prefix_then_exact_name(tmp_path):
    """A trailing decimal is pagination when its prefix resolves, otherwise an exact book name."""
    store = TavernStore(tmp_path / "tavern.sqlite3")
    runtime = TavernRuntime(store)

    prefix_id = store.save_lorebook(
        ImportedLorebook(
            name="Archive",
            source="test",
            raw={"name": "Archive"},
            entries=tuple(
                ImportedLorebookEntry(
                    id=f"archive-{index}",
                    title=f"Archive entry {index}",
                    content="content",
                    keys=("archive",),
                )
                for index in range(1, 26)
            ),
            id="archive-prefix",
        )
    )
    exact_id = store.save_lorebook(
        ImportedLorebook(
            name="Archive 1984",
            source="test",
            raw={"name": "Archive 1984"},
            entries=(ImportedLorebookEntry(id="exact", title="Exact entry", content="content", keys=("exact",)),),
            id="archive-1984",
        )
    )
    fallback_id = store.save_lorebook(
        ImportedLorebook(
            name="Ledger 1984",
            source="test",
            raw={"name": "Ledger 1984"},
            entries=tuple(
                ImportedLorebookEntry(
                    id=f"ledger-{index}",
                    title=f"Ledger entry {index}",
                    content="content",
                    keys=("ledger",),
                )
                for index in range(1, 7)
            ),
            id="book-ledger-1984",
        )
    )

    collision = await runtime.handle_command(
        RPCommand("lore", ["inspect", "Archive", "1984"], "/rp lore inspect Archive 1984"), Event()
    )
    fallback = await runtime.handle_command(
        RPCommand("lore", ["inspect", "Ledger", "1984"], "/rp lore inspect Ledger 1984"), Event()
    )
    no_fuzzy_match = await runtime.handle_command(
        RPCommand("lore", ["inspect", "Ledger", "19840"], "/rp lore inspect Ledger 19840"), Event()
    )

    assert prefix_id == "archive-prefix"
    assert exact_id == "archive-1984"
    assert fallback_id == "book-ledger-1984"
    assert f"Lorebook: Archive ({prefix_id[:8]})" in collision
    assert "Lorebook: Archive 1984" not in collision
    assert "showing entries 1-20 of 25 (page 1/2)" in collision
    assert f"Lorebook: Ledger 1984 ({fallback_id[:8]})" in fallback
    assert "showing entries 1-5 of 6 (page 1/2)" in fallback
    assert no_fuzzy_match == "Lorebook not found: Ledger"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    (
        "keys",
        "secondary_keys",
        "enabled",
        "constant",
        "regex",
        "raw",
        "expected_rejection",
        "expected_fragments",
    ),
    [
        pytest.param(
            ("a" * 256,),
            (),
            True,
            False,
            True,
            {},
            None,
            (f"keys=['{'a' * 256}']", "enabled [regex]"),
            id="max-length-256-allowed",
        ),
        pytest.param(
            ("a" * 257,),
            (),
            True,
            False,
            True,
            {},
            "regex rejected: pattern too long",
            (f"keys=['{'a' * 257}']", "enabled [regex]"),
            id="over-length-257-rejected",
        ),
        pytest.param(
            ("moon\r\n" + " " * 252,),
            (),
            True,
            False,
            True,
            {},
            "regex rejected: pattern too long",
            ("keys=['moon']", "enabled [regex]"),
            id="original-unfolded-length-over-256-rejected",
        ),
        pytest.param(
            ("(a+)+",),
            (),
            True,
            False,
            True,
            {},
            "regex rejected: nested quantifier",
            ("keys=['(a+)+']", "enabled [regex]"),
            id="nested-quantifier-rejected",
        ),
        pytest.param(
            ("(" + "a+" * 129 + ")+",),
            (),
            True,
            False,
            True,
            {},
            "regex rejected: pattern too long",
            ("enabled [regex]",),
            id="length-priority-over-nested-quantifier",
        ),
        pytest.param(
            ("one", "two", "three", "(a+)+"),
            (),
            True,
            False,
            True,
            {},
            "regex rejected: nested quantifier",
            ("keys=['one', 'two', 'three'], ... (+1 keys)",),
            id="fourth-primary-key-inspected-preserving-preview",
        ),
        pytest.param(
            ("moon",),
            ("s1", "s2", "s3", "b" * 257),
            True,
            False,
            True,
            {},
            "regex rejected: pattern too long",
            ("secondary=4, selective-logic=any, secondary-keys=['s1', 's2', 's3'], ... (+1 secondary keys)",),
            id="fourth-secondary-key-inspected-preserving-preview",
        ),
        pytest.param(
            ("moon",),
            ("(a+)+",),
            True,
            False,
            True,
            {},
            "regex rejected: nested quantifier",
            ("secondary=1, selective-logic=any, secondary-keys=['(a+)+']",),
            id="secondary-nested-quantifier-rejected",
        ),
        pytest.param(
            ("a" * 257,),
            ("(a+)+",),
            True,
            False,
            True,
            {},
            "regex rejected: pattern too long",
            ("secondary=1, selective-logic=any, secondary-keys=['(a+)+']",),
            id="primary-rejection-precedes-secondary",
        ),
        pytest.param(
            ("(a+)+", "a" * 257),
            (),
            True,
            False,
            True,
            {},
            "regex rejected: nested quantifier",
            ("keys=['(a+)+',",),
            id="first-primary-rejection-wins",
        ),
        pytest.param(
            ("moon",),
            ("(a+)+", "b" * 257),
            True,
            False,
            True,
            {"selective": False},
            None,
            ("secondary=2, secondary-filter=off, secondary-keys=['(a+)+',",),
            id="selective-false-skips-secondary-rejection",
        ),
        pytest.param(
            ("moon",),
            (),
            True,
            False,
            True,
            {"selective": False},
            None,
            ("enabled [regex]", "keys=['moon'], order=0, position=before_char"),
            id="empty-secondary-with-selective-false-omits-filter-flag",
        ),
        pytest.param(
            ("(a+)+",),
            ("b" * 257,),
            False,
            False,
            True,
            {},
            None,
            ("disabled [regex]",),
            id="disabled-entry-not-rejected",
        ),
        pytest.param(
            ("(a+)+",),
            ("b" * 257,),
            True,
            True,
            True,
            {},
            None,
            ("enabled [constant, regex]",),
            id="constant-entry-not-rejected",
        ),
        pytest.param(
            ("(a+)+", "a" * 257),
            ("(b+)+",),
            True,
            False,
            False,
            {},
            None,
            ("enabled, keys=['(a+)+',",),
            id="plain-non-regex-entry-not-rejected",
        ),
        pytest.param(
            (r"\bmoon(s)?\b",),
            (r"night\s+watch",),
            True,
            False,
            True,
            {},
            None,
            ("enabled [regex]", "secondary=1, selective-logic=any"),
            id="valid-regex-not-rejected",
        ),
        pytest.param(
            ("[unclosed", "[z-\n]"),
            ("a{99999999999999999999}",),
            True,
            False,
            True,
            {},
            None,
            ("enabled [regex]", "keys=['[unclosed', '[z- ]']"),
            id="syntax-error-regex-not-executed-or-rejected",
        ),
    ],
)
async def test_lore_debug_reports_bounded_regex_rejection_reasons(
    tmp_path,
    monkeypatch,
    keys,
    secondary_keys,
    enabled,
    constant,
    regex,
    raw,
    expected_rejection,
    expected_fragments,
):
    import re

    store = TavernStore(tmp_path / "tavern.sqlite3")
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store.start_session(session_key)
    body_sentinel = "SECRET_LORE_BODY_SENTINEL_NEVER_SHOW"
    entry = ImportedLorebookEntry(
        id="entry-1",
        title="EntryOne",
        content=body_sentinel,
        keys=keys,
        secondary_keys=secondary_keys,
        enabled=enabled,
        constant=constant,
        regex=regex,
        raw=raw,
    )
    lorebook_id = store.save_lorebook(
        ImportedLorebook(name="Atlas", source="test", raw={"name": "Atlas"}, entries=(entry,), id="atlas")
    )
    store.set_session_lorebook(session_key, lorebook_id)
    lorebook_before = store.get_lorebook(lorebook_id)
    entries_before = store.list_lorebook_entries(lorebook_id)
    session_before = store.get_active_session(session_key)

    def forbid_regex_exec(*args, **kwargs):
        raise AssertionError("lore_debug must never compile or execute user regexes")

    runtime = TavernRuntime(store)
    with monkeypatch.context() as mp:
        mp.setattr(re, "search", forbid_regex_exec)
        mp.setattr(re, "compile", forbid_regex_exec)
        debug = await runtime.handle_command(RPCommand("lore", ["debug"], "/rp lore debug"), Event())
    inspect_out = await runtime.handle_command(
        RPCommand("lore", ["inspect", lorebook_id], f"/rp lore inspect {lorebook_id}"), Event()
    )

    lines = debug.splitlines()
    assert len(lines) == 3
    detail_line = lines[2]
    assert detail_line.startswith("  - EntryOne: ")
    for fragment in expected_fragments:
        assert fragment in detail_line
    if expected_rejection is None:
        assert "regex rejected" not in debug
        assert "regex error" not in debug
        assert detail_line.endswith(", order=0, position=before_char")
    else:
        assert detail_line.endswith(f", order=0, position=before_char, {expected_rejection}")
        assert "regex error" not in debug

    assert body_sentinel not in debug
    assert "regex rejected" not in inspect_out
    assert "regex error" not in inspect_out
    assert store.get_lorebook(lorebook_id) == lorebook_before
    assert store.list_lorebook_entries(lorebook_id) == entries_before
    assert store.get_active_session(session_key) == session_before


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("primary_keys", "secondary_keys", "session_probe", "expected_rejection"),
    [
        pytest.param(("mo+n",), ("(a+)+",), "moon", "regex rejected: nested quantifier", id="nested-quantifier"),
        pytest.param(("moon",), ("b" * 257,), "The moon rises.", "regex rejected: pattern too long", id="pattern-too-long"),
    ],
)
async def test_lore_runtime_selective_false_skips_secondary_regex_rejection_across_activation_and_debug(
    tmp_path,
    monkeypatch,
    primary_keys,
    secondary_keys,
    session_probe,
    expected_rejection,
):
    import re
    from plugins.hermes_tavern.runtime_prompt_modules import session_lore_modules

    store = TavernStore(tmp_path / "tavern.sqlite3")
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store.start_session(session_key)
    shared_content = "SHARED_MOON_SECRET_LORE"
    entries = tuple(
        ImportedLorebookEntry(
            id=entry_id,
            title=title,
            content=shared_content,
            keys=primary_keys,
            secondary_keys=secondary_keys,
            enabled=True,
            constant=False,
            regex=True,
            raw=raw,
        )
        for entry_id, title, raw in (
            ("selective-off", "SelectiveOff", {"selective": False}),
            ("selective-on", "SelectiveOn", {"selective": True}),
            ("selective-default", "SelectiveDefault", {}),
        )
    )
    lorebook_id = store.save_lorebook(
        ImportedLorebook(name="Atlas", source="test", raw={"name": "Atlas"}, entries=entries, id="atlas")
    )
    store.set_session_lorebook(session_key, lorebook_id)
    lorebook_before = store.get_lorebook(lorebook_id)
    entries_before = store.list_lorebook_entries(lorebook_id)
    session_before = store.get_active_session(session_key)
    assert session_before is not None

    runtime = TavernRuntime(store)
    real_search = re.search

    def guarded_activation_search(pattern, string, flags=0):
        if pattern in secondary_keys:
            raise AssertionError(f"re.search should not execute rejected secondary key {pattern!r}")
        return real_search(pattern, string, flags=flags)

    def forbid_regex_exec(*args, **kwargs):
        raise AssertionError("lore_debug must never compile or execute user regexes")

    with monkeypatch.context() as mp:
        mp.setattr("plugins.hermes_tavern.lorebook.re.search", guarded_activation_search)
        modules = session_lore_modules(runtime, session_before, session_probe, [])
        tested = await runtime.handle_command(RPCommand("lore", ["test", "moon"], "/rp lore test moon"), Event())

    with monkeypatch.context() as mp:
        mp.setattr(re, "search", forbid_regex_exec)
        mp.setattr(re, "compile", forbid_regex_exec)
        debug = await runtime.handle_command(RPCommand("lore", ["debug"], "/rp lore debug"), Event())

    assert [(module.name, module.content) for module in modules] == [
        ("lore:SelectiveOff", shared_content),
    ]

    tested_lines = tested.splitlines()
    assert "Lorebook test: 1 matched, 2 excluded," in tested_lines[0]
    assert f"  + SelectiveOff: key match: {primary_keys[0]} | secondary-filter=off | position=before_char" in tested_lines
    assert f"  - SelectiveOn: {expected_rejection} | selective-logic=any | position=before_char" in tested_lines
    assert f"  - SelectiveDefault: {expected_rejection} | selective-logic=any | position=before_char" in tested_lines
    assert shared_content not in tested

    debug_lines = {
        line.split(": ", 1)[0].removeprefix("  - "): line
        for line in debug.splitlines()
        if line.startswith("  - ")
    }
    assert set(debug_lines) == {"SelectiveOff", "SelectiveOn", "SelectiveDefault"}
    assert "[regex]" in debug_lines["SelectiveOff"]
    assert "secondary-filter=off" in debug_lines["SelectiveOff"]
    assert debug_lines["SelectiveOff"].endswith(", order=0, position=before_char")
    assert "regex rejected" not in debug_lines["SelectiveOff"]
    assert "regex error" not in debug_lines["SelectiveOff"]
    for control_title in ("SelectiveOn", "SelectiveDefault"):
        assert "secondary-filter=off" not in debug_lines[control_title]
        assert debug_lines[control_title].endswith(f", order=0, position=before_char, {expected_rejection}")
        assert "regex error" not in debug_lines[control_title]
    assert shared_content not in debug

    assert store.get_lorebook(lorebook_id) == lorebook_before
    assert store.list_lorebook_entries(lorebook_id) == entries_before
    assert store.get_active_session(session_key) == session_before


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("secondary_key", "expected_reason", "exact_reason"),
    [
        pytest.param("[", "regex error: ", False, id="syntax-error"),
        pytest.param("night", "secondary key filter miss", True, id="filter-miss"),
    ],
)
async def test_lore_runtime_selective_false_skips_executable_secondary_regex_across_activation_and_debug(
    tmp_path,
    monkeypatch,
    secondary_key,
    expected_reason,
    exact_reason,
):
    import re
    from plugins.hermes_tavern.runtime_prompt_modules import session_lore_modules

    store = TavernStore(tmp_path / "tavern.sqlite3")
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store.start_session(session_key)
    shared_content = "SHARED_MOON_SECRET_LORE"
    entries = tuple(
        ImportedLorebookEntry(
            id=entry_id,
            title=title,
            content=shared_content,
            keys=("mo+n",),
            secondary_keys=(secondary_key,),
            enabled=True,
            constant=False,
            regex=True,
            raw=raw,
        )
        for entry_id, title, raw in (
            ("selective-off", "SelectiveOff", {"selective": False}),
            ("selective-on", "SelectiveOn", {"selective": True}),
            ("selective-default", "SelectiveDefault", {}),
        )
    )
    lorebook_id = store.save_lorebook(
        ImportedLorebook(name="Atlas", source="test", raw={"name": "Atlas"}, entries=entries, id="atlas")
    )
    store.set_session_lorebook(session_key, lorebook_id)
    lorebook_before = store.get_lorebook(lorebook_id)
    entries_before = store.list_lorebook_entries(lorebook_id)
    session_before = store.get_active_session(session_key)
    assert session_before is not None

    runtime = TavernRuntime(store)
    real_search = re.search
    recorded_patterns: list[str] = []

    def spy_activation_search(pattern, string, flags=0):
        recorded_patterns.append(pattern)
        return real_search(pattern, string, flags=flags)

    def forbid_regex_exec(*args, **kwargs):
        raise AssertionError("lore_debug must never compile or execute user regexes")

    with monkeypatch.context() as mp:
        mp.setattr("plugins.hermes_tavern.lorebook.re.search", spy_activation_search)
        modules = session_lore_modules(runtime, session_before, "moon", [])
        tested = await runtime.handle_command(RPCommand("lore", ["test", "moon"], "/rp lore test moon"), Event())

    with monkeypatch.context() as mp:
        mp.setattr(re, "search", forbid_regex_exec)
        mp.setattr(re, "compile", forbid_regex_exec)
        debug = await runtime.handle_command(RPCommand("lore", ["debug"], "/rp lore debug"), Event())

    assert recorded_patterns.count("mo+n") == 6
    assert recorded_patterns.count(secondary_key) == 4
    assert [(module.name, module.content) for module in modules] == [
        ("lore:SelectiveOff", shared_content),
    ]

    tested_lines = tested.splitlines()
    assert "Lorebook test: 1 matched, 2 excluded," in tested_lines[0]
    assert "  + SelectiveOff: key match: mo+n | secondary-filter=off | position=before_char" in tested_lines
    for control_title in ("SelectiveOn", "SelectiveDefault"):
        prefix = f"  - {control_title}: "
        suffix = " | selective-logic=any | position=before_char"
        matching = [line for line in tested_lines if line.startswith(prefix) and line.endswith(suffix)]
        assert len(matching) == 1
        reason = matching[0].removeprefix(prefix).removesuffix(suffix)
        if exact_reason:
            assert reason == expected_reason
        else:
            assert reason.startswith(expected_reason)
    assert shared_content not in tested

    debug_lines = {
        line.split(": ", 1)[0].removeprefix("  - "): line
        for line in debug.splitlines()
        if line.startswith("  - ")
    }
    assert set(debug_lines) == {"SelectiveOff", "SelectiveOn", "SelectiveDefault"}
    assert "[regex]" in debug_lines["SelectiveOff"]
    assert "secondary-filter=off" in debug_lines["SelectiveOff"]
    assert debug_lines["SelectiveOff"].endswith(", order=0, position=before_char")
    assert "regex rejected" not in debug_lines["SelectiveOff"]
    assert "regex error" not in debug_lines["SelectiveOff"]
    for control_title in ("SelectiveOn", "SelectiveDefault"):
        assert "secondary-filter=off" not in debug_lines[control_title]
        assert debug_lines[control_title].endswith(", order=0, position=before_char")
        assert "regex rejected" not in debug_lines[control_title]
        assert "regex error" not in debug_lines[control_title]
    assert shared_content not in debug

    assert store.get_lorebook(lorebook_id) == lorebook_before
    assert store.list_lorebook_entries(lorebook_id) == entries_before
    assert store.get_active_session(session_key) == session_before


_LORE_DEBUG_LEAK = "SECRET_LORE_BODY_SENTINEL_NEVER_SHOW"


async def _probe_lore_debug_regex_gate(
    tmp_path,
    monkeypatch,
    *,
    content,
    probability,
    raw,
    keys,
    secondary_keys,
):
    """Run lore debug and return the detail line plus keys scanned for rejection."""
    import re

    store = TavernStore(tmp_path / "tavern.sqlite3")
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store.start_session(session_key)
    entry = ImportedLorebookEntry(
        id="entry-1",
        title="EntryOne",
        content=content,
        keys=keys,
        secondary_keys=secondary_keys,
        enabled=True,
        constant=False,
        regex=True,
        probability=probability,
        raw={"hidden_body": _LORE_DEBUG_LEAK, **raw},
    )
    lorebook_id = store.save_lorebook(
        ImportedLorebook(name="Atlas", source="test", raw={"name": "Atlas"}, entries=(entry,), id="atlas")
    )
    store.set_session_lorebook(session_key, lorebook_id)
    lorebook_before = store.get_lorebook(lorebook_id)
    entries_before = store.list_lorebook_entries(lorebook_id)
    session_before = store.get_active_session(session_key)
    runtime = TavernRuntime(store)
    scanned: list[str] = []
    real_reason = runtime_lore.regex_key_rejection_reason

    def spy_reason(key: str):
        scanned.append(key)
        return real_reason(key)

    def forbid_regex_exec(*args, **kwargs):
        raise AssertionError("lore_debug must never compile or execute user regexes")

    with monkeypatch.context() as mp:
        mp.setattr(runtime_lore, "regex_key_rejection_reason", spy_reason)
        mp.setattr(re, "search", forbid_regex_exec)
        mp.setattr(re, "compile", forbid_regex_exec)
        debug = await runtime.handle_command(RPCommand("lore", ["debug"], "/rp lore debug"), Event())

    lines = debug.splitlines()
    assert len(lines) == 3
    detail = lines[2]
    assert detail.startswith("  - EntryOne: ")
    assert "enabled [regex]" in detail
    assert _LORE_DEBUG_LEAK not in debug
    if content.strip():
        assert content.strip() not in debug
    assert "regex error" not in debug
    assert store.get_lorebook(lorebook_id) == lorebook_before
    assert store.list_lorebook_entries(lorebook_id) == entries_before
    assert store.get_active_session(session_key) == session_before
    return detail, tuple(scanned), debug


@pytest.mark.asyncio
@pytest.mark.parametrize("key_position", ("primary", "secondary"))
@pytest.mark.parametrize(
    ("pattern", "regex_reason"),
    [
        pytest.param("(a+)+", "regex rejected: nested quantifier", id="nested"),
        pytest.param("b" * 257, "regex rejected: pattern too long", id="overlong"),
    ],
)
@pytest.mark.parametrize(
    ("content", "probability", "raw", "eligible"),
    [
        pytest.param("", 1.0, {}, False, id="blank-content"),
        pytest.param(" \n\t ", 1.0, {}, False, id="whitespace-content"),
        pytest.param(_LORE_DEBUG_LEAK, 0.0, {}, False, id="zero-probability"),
        pytest.param(_LORE_DEBUG_LEAK, -0.25, {}, False, id="negative-probability"),
        pytest.param(_LORE_DEBUG_LEAK, 0.0, {"useProbability": False}, True, id="zero-use-probability-false"),
        pytest.param(_LORE_DEBUG_LEAK, 0.4, {}, True, id="positive-probability"),
        pytest.param(_LORE_DEBUG_LEAK, 1.0, {"useProbability": False}, True, id="certain-use-probability-false"),
    ],
)
async def test_lore_debug_regex_rejection_follows_activation_eligibility(
    tmp_path,
    monkeypatch,
    key_position,
    pattern,
    regex_reason,
    content,
    probability,
    raw,
    eligible,
):
    """Ineligible rows skip key scans; eligible rows still report the regex reason."""
    if key_position == "primary":
        keys = (pattern,)
        secondary_keys = ()
        expected_scanned = (pattern,) if eligible else ()
    else:
        keys = ("moon",)
        secondary_keys = (pattern,)
        expected_scanned = ("moon", pattern) if eligible else ()
    detail, scanned, debug = await _probe_lore_debug_regex_gate(
        tmp_path,
        monkeypatch,
        content=content,
        probability=probability,
        raw=raw,
        keys=keys,
        secondary_keys=secondary_keys,
    )
    assert scanned == expected_scanned
    if eligible:
        assert detail.endswith(f", order=0, position=before_char, {regex_reason}")
    else:
        assert detail.endswith(", order=0, position=before_char")
        assert "regex rejected" not in debug
    if key_position == "primary":
        assert "secondary=" not in detail
    else:
        assert "secondary=1, selective-logic=any" in detail
        assert "secondary-filter=off" not in detail
        assert "keys=['moon']" in detail


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("content", "probability", "raw", "keys", "secondary_keys", "expected_rejection", "expected_scanned", "selective_off"),
    [
        pytest.param(
            _LORE_DEBUG_LEAK, 1.0, {},
            ("(a+)+",), ("b" * 257,),
            "regex rejected: nested quantifier", ("(a+)+",), False,
            id="primary-nested-precedes-secondary-overlong",
        ),
        pytest.param(
            _LORE_DEBUG_LEAK, 0.5, {},
            ("a" * 257,), ("(b+)+",),
            "regex rejected: pattern too long", ("a" * 257,), False,
            id="primary-overlong-precedes-secondary-nested",
        ),
        pytest.param(
            _LORE_DEBUG_LEAK, 0.0, {"useProbability": False},
            ("(a+)+", "c" * 257), ("(b+)+",),
            "regex rejected: nested quantifier", ("(a+)+",), False,
            id="disabled-roll-keeps-first-primary-rejection",
        ),
        pytest.param(
            "", 0.0, {},
            ("(a+)+",), ("b" * 257,),
            None, (), False,
            id="blank-and-zero-precede-regex-scan",
        ),
        pytest.param(
            " \n\t ", 0.0, {"useProbability": True},
            ("a" * 257,), ("(b+)+",),
            None, (), False,
            id="whitespace-precedes-regex-scan",
        ),
        pytest.param(
            _LORE_DEBUG_LEAK, 0.0, {"selective": False, "useProbability": False},
            ("moon",), ("(a+)+", "d" * 257),
            None, ("moon",), True,
            id="disabled-roll-preserves-selective-false",
        ),
        pytest.param(
            _LORE_DEBUG_LEAK, 0.25, {"selective": False},
            ("moon",), ("(a+)+",),
            None, ("moon",), True,
            id="positive-probability-preserves-selective-false",
        ),
        pytest.param(
            _LORE_DEBUG_LEAK, 0.0, {"selective": False, "useProbability": False},
            ("(a+)+",), ("b" * 257,),
            "regex rejected: nested quantifier", ("(a+)+",), True,
            id="disabled-roll-still-reports-primary-when-selective-off",
        ),
        pytest.param(
            _LORE_DEBUG_LEAK, 1.0, {},
            ("(a+)+",), ("moon", ["moon"]),
            "invalid key nesting", (), False,
            id="nested-secondary-precedes-rejected-primary",
        ),
    ],
)
async def test_lore_debug_regex_rejection_reason_precedence(
    tmp_path,
    monkeypatch,
    content,
    probability,
    raw,
    keys,
    secondary_keys,
    expected_rejection,
    expected_scanned,
    selective_off,
):
    """Eligibility wins over regex reasons; primary wins over secondary; selective stays off."""
    detail, scanned, debug = await _probe_lore_debug_regex_gate(
        tmp_path,
        monkeypatch,
        content=content,
        probability=probability,
        raw=raw,
        keys=keys,
        secondary_keys=secondary_keys,
    )
    assert scanned == expected_scanned
    if selective_off:
        assert "secondary-filter=off" in detail
    else:
        assert "secondary-filter=off" not in detail
    if expected_rejection is None:
        assert detail.endswith(", order=0, position=before_char")
        assert "regex rejected" not in debug
    else:
        marker = ", secondary-filter=off" if selective_off else ", selective-logic=any"
        assert marker in detail
        assert detail.endswith(f", order=0, position=before_char, {expected_rejection}")
        assert "regex error" not in debug
        if not expected_rejection.startswith("regex "):
            assert "regex rejected" not in debug


_INVALID_NESTED_SECONDARY = ("moon", ["moon"])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    (
        "keys",
        "regex",
        "enabled",
        "constant",
        "content",
        "probability",
        "raw",
        "matcher_matched",
        "matcher_reason",
        "state_fragment",
    ),
    [
        pytest.param(
            ("moon",), False, True, False, _LORE_DEBUG_LEAK, 1.0, {},
            False, "invalid key nesting",
            "enabled, keys=['moon']",
            id="literal-primary",
        ),
        pytest.param(
            (), True, True, False, _LORE_DEBUG_LEAK, 1.0, {},
            False, "invalid key nesting",
            "enabled [regex], keys=[]",
            id="empty-primary",
        ),
        pytest.param(
            ("moon",), False, True, False, _LORE_DEBUG_LEAK, 1.0, {"selective": False},
            True, "key match: moon",
            "enabled, keys=['moon']",
            id="selective-off",
        ),
        pytest.param(
            ("moon",), False, False, False, _LORE_DEBUG_LEAK, 1.0, {},
            False, "disabled",
            "disabled, keys=['moon']",
            id="disabled",
        ),
        pytest.param(
            ("moon",), False, True, True, _LORE_DEBUG_LEAK, 1.0, {},
            True, "constant",
            "enabled [constant], keys=['moon']",
            id="constant",
        ),
        pytest.param(
            ("moon",), False, True, False, " \n\t ", 1.0, {},
            False, "empty content",
            "enabled, keys=['moon']",
            id="blank",
        ),
        pytest.param(
            ("moon",), False, True, False, _LORE_DEBUG_LEAK, 0.0, {},
            False, "probability=0",
            "enabled, keys=['moon']",
            id="probability-zero",
        ),
    ],
)
async def test_lore_debug_invalid_secondary_nesting_matches_literal_and_empty_primary(
    tmp_path,
    monkeypatch,
    keys,
    regex,
    enabled,
    constant,
    content,
    probability,
    raw,
    matcher_matched,
    matcher_reason,
    state_fragment,
):
    """Literal and empty primaries share the matcher's invalid-nesting rejection without regex scans."""
    import re

    store = TavernStore(tmp_path / "tavern.sqlite3")
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store.start_session(session_key)
    entry = ImportedLorebookEntry(
        id="entry-1",
        title="EntryOne",
        content=content,
        keys=keys,
        secondary_keys=_INVALID_NESTED_SECONDARY,
        enabled=enabled,
        constant=constant,
        regex=regex,
        probability=probability,
        raw={"hidden_body": _LORE_DEBUG_LEAK, **raw},
    )
    lorebook_id = store.save_lorebook(
        ImportedLorebook(name="Atlas", source="test", raw={"name": "Atlas"}, entries=(entry,), id="atlas")
    )
    store.set_session_lorebook(session_key, lorebook_id)
    lorebook_before = store.get_lorebook(lorebook_id)
    entries_before = store.list_lorebook_entries(lorebook_id)
    session_before = store.get_active_session(session_key)
    runtime = TavernRuntime(store)
    scanned: list[str] = []
    real_reason = runtime_lore.regex_key_rejection_reason

    def spy_reason(key: str):
        scanned.append(key)
        return real_reason(key)

    def forbid_regex_exec(*args, **kwargs):
        raise AssertionError("invalid secondary nesting must not compile or execute regexes")

    with monkeypatch.context() as mp:
        mp.setattr(runtime_lore, "regex_key_rejection_reason", spy_reason)
        mp.setattr(match_lorebook_entries.__module__ + ".regex_key_rejection_reason", spy_reason)
        mp.setattr(re, "search", forbid_regex_exec)
        mp.setattr(re, "compile", forbid_regex_exec)
        debug = await runtime.handle_command(RPCommand("lore", ["debug"], "/rp lore debug"), Event())
        matched = match_lorebook_entries(entries_before, "The moon rises.")

    lines = debug.splitlines()
    assert len(lines) == 3
    detail = lines[2]
    assert detail.startswith("  - EntryOne: ")
    assert state_fragment in detail
    assert "secondary=" not in detail
    assert _LORE_DEBUG_LEAK not in debug
    assert "regex rejected" not in debug
    assert "regex error" not in debug
    if raw.get("selective") is False:
        assert "secondary-filter=off" in detail
        assert "selective-logic" not in detail
    else:
        assert "selective-logic=any" in detail
        assert "secondary-filter=off" not in detail
    if matcher_reason == "invalid key nesting":
        assert detail.endswith(
            f", selective-logic=any, order=0, position=before_char, {matcher_reason}"
        )
    elif raw.get("selective") is False:
        assert detail.endswith(", secondary-filter=off, order=0, position=before_char")
        assert "invalid key nesting" not in debug
    else:
        assert detail.endswith(", selective-logic=any, order=0, position=before_char")
        assert "invalid key nesting" not in debug
    if matcher_matched:
        assert [item.reason for item in matched.matches] == [matcher_reason]
        assert matched.excluded == ()
    else:
        assert matched.matches == ()
        assert [item.reason for item in matched.excluded] == [matcher_reason]
    assert scanned == []
    assert store.get_lorebook(lorebook_id) == lorebook_before
    assert store.list_lorebook_entries(lorebook_id) == entries_before
    assert store.get_active_session(session_key) == session_before


@pytest.mark.asyncio
async def test_lore_debug_selective_false_nested_secondary_still_reports_primary_regex_rejection(
    tmp_path,
    monkeypatch,
):
    """Selective-off still scans a rejected regex primary and never the nested secondary."""
    import re

    store = TavernStore(tmp_path / "tavern.sqlite3")
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store.start_session(session_key)
    entry = ImportedLorebookEntry(
        id="entry-1",
        title="EntryOne",
        content=_LORE_DEBUG_LEAK,
        keys=("(a+)+",),
        secondary_keys=_INVALID_NESTED_SECONDARY,
        enabled=True,
        constant=False,
        regex=True,
        probability=1,
        raw={"selective": False, "hidden_body": _LORE_DEBUG_LEAK},
    )
    lorebook_id = store.save_lorebook(
        ImportedLorebook(name="Atlas", source="test", raw={"name": "Atlas"}, entries=(entry,), id="atlas")
    )
    store.set_session_lorebook(session_key, lorebook_id)
    lorebook_before = store.get_lorebook(lorebook_id)
    entries_before = store.list_lorebook_entries(lorebook_id)
    session_before = store.get_active_session(session_key)
    runtime = TavernRuntime(store)
    scanned: list[str] = []
    real_reason = runtime_lore.regex_key_rejection_reason

    def spy_reason(key: str):
        scanned.append(key)
        return real_reason(key)

    def forbid_regex_exec(*args, **kwargs):
        raise AssertionError("rejected regex must not be compiled or executed")

    with monkeypatch.context() as mp:
        mp.setattr(runtime_lore, "regex_key_rejection_reason", spy_reason)
        mp.setattr(match_lorebook_entries.__module__ + ".regex_key_rejection_reason", spy_reason)
        mp.setattr(re, "search", forbid_regex_exec)
        mp.setattr(re, "compile", forbid_regex_exec)
        debug = await runtime.handle_command(RPCommand("lore", ["debug"], "/rp lore debug"), Event())
        matched = match_lorebook_entries(entries_before, "The moon rises.")

    lines = debug.splitlines()
    assert len(lines) == 3
    detail = lines[2]
    assert detail.startswith("  - EntryOne: ")
    assert "enabled [regex]" in detail
    assert "secondary=" not in detail
    assert "secondary-filter=off" in detail
    assert "selective-logic" not in detail
    assert "invalid key nesting" not in debug
    assert detail.endswith(
        ", secondary-filter=off, order=0, position=before_char, regex rejected: nested quantifier"
    )
    assert _LORE_DEBUG_LEAK not in debug
    assert matched.matches == ()
    assert [item.reason for item in matched.excluded] == ["regex rejected: nested quantifier"]
    assert "invalid key nesting" not in matched.excluded[0].reason
    assert _LORE_DEBUG_LEAK not in matched.excluded[0].reason
    assert scanned == ["(a+)+", "(a+)+"]
    assert store.get_lorebook(lorebook_id) == lorebook_before
    assert store.list_lorebook_entries(lorebook_id) == entries_before
    assert store.get_active_session(session_key) == session_before


@pytest.mark.asyncio
async def test_lore_runtime_selective_false_valid_regex_primary_ignores_nested_secondary(
    tmp_path,
    monkeypatch,
):
    """Selective-off matches a valid regex primary and never scans nested secondary keys."""
    import re
    from plugins.hermes_tavern.runtime_prompt_modules import session_lore_modules

    store = TavernStore(tmp_path / "tavern.sqlite3")
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store.start_session(session_key)
    content = "SHARED_MOON_SECRET_LORE"
    entry = ImportedLorebookEntry(
        id="entry-1",
        title="EntryOne",
        content=content,
        keys=("mo+n",),
        secondary_keys=_INVALID_NESTED_SECONDARY,
        enabled=True,
        constant=False,
        regex=True,
        probability=1,
        raw={"selective": False, "hidden_body": content},
    )
    lorebook_id = store.save_lorebook(
        ImportedLorebook(name="Atlas", source="test", raw={"name": "Atlas"}, entries=(entry,), id="atlas")
    )
    store.set_session_lorebook(session_key, lorebook_id)
    lorebook_before = store.get_lorebook(lorebook_id)
    entries_before = store.list_lorebook_entries(lorebook_id)
    session_before = store.get_active_session(session_key)
    assert session_before is not None
    runtime = TavernRuntime(store)
    scanned: list[str] = []
    searched: list[str] = []
    real_reason = runtime_lore.regex_key_rejection_reason
    real_search = re.search

    def spy_reason(key: str):
        scanned.append(key)
        return real_reason(key)

    def spy_search(pattern, string, flags=0):
        searched.append(pattern)
        return real_search(pattern, string, flags=flags)

    def forbid_regex_exec(*args, **kwargs):
        raise AssertionError("lore_debug must never compile or execute user regexes")

    with monkeypatch.context() as mp:
        mp.setattr(runtime_lore, "regex_key_rejection_reason", spy_reason)
        mp.setattr(match_lorebook_entries.__module__ + ".regex_key_rejection_reason", spy_reason)
        mp.setattr(match_lorebook_entries.__module__ + ".re.search", spy_search)
        modules = session_lore_modules(runtime, session_before, "moon", [])
        tested = await runtime.handle_command(RPCommand("lore", ["test", "moon"], "/rp lore test moon"), Event())

    activation_scans = list(scanned)
    with monkeypatch.context() as mp:
        mp.setattr(runtime_lore, "regex_key_rejection_reason", spy_reason)
        mp.setattr(re, "search", forbid_regex_exec)
        mp.setattr(re, "compile", forbid_regex_exec)
        debug = await runtime.handle_command(RPCommand("lore", ["debug"], "/rp lore debug"), Event())

    assert [(module.name, module.content) for module in modules] == [
        ("lore:EntryOne", content),
    ]
    tested_lines = tested.splitlines()
    assert "Lorebook test: 1 matched, 0 excluded," in tested_lines[0]
    assert "  + EntryOne: key match: mo+n | secondary-filter=off | position=before_char" in tested_lines
    assert content not in tested
    assert searched == ["mo+n", "mo+n"]

    lines = debug.splitlines()
    assert len(lines) == 3
    detail = lines[2]
    assert detail.startswith("  - EntryOne: ")
    assert "enabled [regex]" in detail
    assert "secondary=" not in detail
    assert "secondary-filter=off" in detail
    assert "selective-logic" not in detail
    assert "invalid key nesting" not in debug
    assert "regex rejected" not in debug
    assert "regex error" not in debug
    assert detail.endswith(", secondary-filter=off, order=0, position=before_char")
    assert content not in debug
    assert activation_scans == ["mo+n", "mo+n"]
    assert scanned == ["mo+n", "mo+n", "mo+n"]
    assert store.get_lorebook(lorebook_id) == lorebook_before
    assert store.list_lorebook_entries(lorebook_id) == entries_before
    assert store.get_active_session(session_key) == session_before



@pytest.mark.asyncio
async def test_lore_inspect_reports_nested_secondary_keys_with_persisted_selective_logic(tmp_path):
    """Inspect reports active nested secondary keys and the persisted selective logic."""
    store = TavernStore(tmp_path / "tavern.sqlite3")
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store.start_session(session_key)
    runtime = TavernRuntime(store)
    nested_secondary = ["moon", ["moon"]]
    lorebook_id = store.save_lorebook(
        ImportedLorebook(
            name="Nested Inspect",
            source="test",
            raw={"name": "Nested Inspect"},
            entries=(
                ImportedLorebookEntry(
                    id="not-any",
                    title="LogicNotAny",
                    content="Not any lore",
                    keys=("moon",),
                    secondary_keys=("moon",),
                    insertion_order=0,
                    raw={"selectiveLogic": 2},
                ),
                ImportedLorebookEntry(
                    id="omitted",
                    title="SelectiveOmitted",
                    content="Omitted lore",
                    keys=("moon",),
                    secondary_keys=("moon",),
                    insertion_order=1,
                    raw={},
                ),
                ImportedLorebookEntry(
                    id="bool-logic",
                    title="LogicBool",
                    content="Bool lore",
                    keys=("moon",),
                    secondary_keys=("moon",),
                    insertion_order=2,
                    raw={"selectiveLogic": True},
                ),
                ImportedLorebookEntry(
                    id="selective-off",
                    title="SelectiveOff",
                    content="Off lore",
                    keys=("moon",),
                    secondary_keys=("moon",),
                    insertion_order=3,
                    raw={"selective": False, "selectiveLogic": 2},
                ),
                ImportedLorebookEntry(
                    id="healthy",
                    title="HealthyMoon",
                    content="Healthy lore",
                    keys=("moon",),
                    secondary_keys=("tide",),
                    insertion_order=4,
                    raw={},
                ),
            ),
            id="nested-inspect",
        )
    )
    with store.connect() as conn:
        for title in ("LogicNotAny", "SelectiveOmitted", "LogicBool", "SelectiveOff"):
            updated = conn.execute(
                "UPDATE lorebook_entries SET secondary_keys_json = ? WHERE lorebook_id = ? AND title = ?",
                (json.dumps(nested_secondary), lorebook_id, title),
            )
            assert updated.rowcount == 1
        stored = conn.execute(
            "SELECT title, secondary_keys_json, raw_json FROM lorebook_entries WHERE lorebook_id = ? ORDER BY insertion_order",
            (lorebook_id,),
        ).fetchall()
    assert [json.loads(row["secondary_keys_json"]) for row in stored[:4]] == [nested_secondary] * 4
    assert json.loads(stored[0]["raw_json"])["selectiveLogic"] == 2
    assert "selective" not in json.loads(stored[1]["raw_json"])
    assert json.loads(stored[2]["raw_json"])["selectiveLogic"] is True
    assert json.loads(stored[3]["raw_json"])["selective"] is False
    store.set_session_lorebook(session_key, lorebook_id)

    inspected = await runtime.handle_command(
        RPCommand("lore", ["inspect", lorebook_id, "20"], f"/rp lore inspect {lorebook_id} 20"),
        Event(),
    )
    debug = await runtime.handle_command(RPCommand("lore", ["debug"], "/rp lore debug"), Event())
    tested = await runtime.handle_command(
        RPCommand("lore", ["test", "moon"], "/rp lore test moon"),
        Event(),
    )

    inspect_lines = {
        line.split(" [", 1)[0].removeprefix("  - "): line
        for line in inspected.splitlines()
        if line.startswith("  - ")
    }
    assert "selective-logic=not-any" in inspect_lines["LogicNotAny"]
    assert "invalid key nesting" in inspect_lines["LogicNotAny"]
    assert "selective-logic=any" in inspect_lines["SelectiveOmitted"]
    assert "invalid key nesting" in inspect_lines["SelectiveOmitted"]
    assert "selective-logic=any" in inspect_lines["LogicBool"]
    assert "invalid key nesting" in inspect_lines["LogicBool"]
    assert "secondary-filter=off" in inspect_lines["SelectiveOff"]
    assert "invalid key nesting" not in inspect_lines["SelectiveOff"]
    assert "selective-logic" not in inspect_lines["SelectiveOff"]
    for title in ("LogicNotAny", "SelectiveOmitted", "LogicBool", "SelectiveOff"):
        assert "secondary-keys=" not in inspect_lines[title]
        assert '["moon"]' not in inspect_lines[title]
        assert "keys=[moon]" in inspect_lines[title]
    assert (
        "HealthyMoon [enabled, secondary=1, selective-logic=any]: keys=[moon] secondary-keys=[tide]"
        in inspect_lines["HealthyMoon"]
    )
    assert "invalid key nesting" not in inspect_lines["HealthyMoon"]

    debug_lines = {
        line.split(": ", 1)[0].removeprefix("  - "): line
        for line in debug.splitlines()
        if line.startswith("  - ")
    }
    assert debug_lines["LogicNotAny"].endswith(
        ", selective-logic=not-any, order=0, position=before_char, invalid key nesting"
    )
    assert debug_lines["SelectiveOmitted"].endswith(
        ", selective-logic=any, order=1, position=before_char, invalid key nesting"
    )
    assert debug_lines["LogicBool"].endswith(
        ", selective-logic=any, order=2, position=before_char, invalid key nesting"
    )
    assert "secondary-filter=off" in debug_lines["SelectiveOff"]
    assert "selective-logic" not in debug_lines["SelectiveOff"]
    assert "invalid key nesting" not in debug_lines["SelectiveOff"]
    assert debug_lines["SelectiveOff"].endswith(
        ", secondary-filter=off, order=3, position=before_char"
    )
    for title in ("LogicNotAny", "SelectiveOmitted", "LogicBool", "SelectiveOff"):
        assert "secondary=" not in debug_lines[title]
        assert "secondary-keys=" not in debug_lines[title]
        assert '["moon"]' not in debug_lines[title]
    assert (
        "  - HealthyMoon: enabled, keys=['moon'], secondary=1, selective-logic=any, "
        "secondary-keys=['tide'], order=4, position=before_char"
        in debug_lines["HealthyMoon"]
    )

    tested_lines = tested.splitlines()
    assert "  - LogicNotAny: invalid key nesting | selective-logic=not-any | position=before_char" in tested_lines
    assert "  - SelectiveOmitted: invalid key nesting | selective-logic=any | position=before_char" in tested_lines
    assert "  - LogicBool: invalid key nesting | selective-logic=any | position=before_char" in tested_lines
    assert "  + SelectiveOff: key match: moon | secondary-filter=off | position=before_char" in tested_lines
    assert "selective-logic" not in next(line for line in tested_lines if "SelectiveOff:" in line)
    assert '["moon"]' not in tested
    assert "secondary-keys=" not in tested


@pytest.mark.asyncio
async def test_lore_runtime_selective_on_valid_regex_primary_rejects_nested_secondary(
    tmp_path,
    monkeypatch,
):
    """Selective-on and omitted selective reject a valid regex primary before any scan."""
    import re
    from plugins.hermes_tavern.runtime_prompt_modules import session_lore_modules

    store = TavernStore(tmp_path / "tavern.sqlite3")
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    store.start_session(session_key)
    content = "SHARED_MOON_SECRET_LORE"
    entries = (
        ImportedLorebookEntry(
            id="entry-selective",
            title="SelectiveOn",
            content=content,
            keys=("mo+n",),
            secondary_keys=_INVALID_NESTED_SECONDARY,
            enabled=True,
            constant=False,
            regex=True,
            probability=1,
            raw={"selective": True, "hidden_body": content},
        ),
        ImportedLorebookEntry(
            id="entry-omitted",
            title="SelectiveOmitted",
            content=content,
            keys=("mo+n",),
            secondary_keys=_INVALID_NESTED_SECONDARY,
            enabled=True,
            constant=False,
            regex=True,
            probability=1,
            raw={"hidden_body": content},
        ),
    )
    lorebook_id = store.save_lorebook(
        ImportedLorebook(name="Atlas", source="test", raw={"name": "Atlas"}, entries=entries, id="atlas")
    )
    store.set_session_lorebook(session_key, lorebook_id)
    lorebook_before = store.get_lorebook(lorebook_id)
    entries_before = store.list_lorebook_entries(lorebook_id)
    session_before = store.get_active_session(session_key)
    assert session_before is not None
    runtime = TavernRuntime(store)
    scanned: list[str] = []
    searched: list[str] = []
    real_reason = runtime_lore.regex_key_rejection_reason
    real_search = re.search

    def spy_reason(key: str):
        scanned.append(key)
        return real_reason(key)

    def spy_search(pattern, string, flags=0):
        searched.append(pattern)
        return real_search(pattern, string, flags=flags)

    def forbid_regex_exec(*args, **kwargs):
        raise AssertionError("lore_debug must never compile or execute user regexes")

    with monkeypatch.context() as mp:
        mp.setattr(runtime_lore, "regex_key_rejection_reason", spy_reason)
        mp.setattr(match_lorebook_entries.__module__ + ".regex_key_rejection_reason", spy_reason)
        mp.setattr(match_lorebook_entries.__module__ + ".re.search", spy_search)
        modules = session_lore_modules(runtime, session_before, "moon", [])
        tested = await runtime.handle_command(RPCommand("lore", ["test", "moon"], "/rp lore test moon"), Event())

    with monkeypatch.context() as mp:
        mp.setattr(runtime_lore, "regex_key_rejection_reason", spy_reason)
        mp.setattr(re, "search", forbid_regex_exec)
        mp.setattr(re, "compile", forbid_regex_exec)
        debug = await runtime.handle_command(RPCommand("lore", ["debug"], "/rp lore debug"), Event())

    assert modules == []
    tested_lines = tested.splitlines()
    assert "Lorebook test: 0 matched, 2 excluded," in tested_lines[0]
    assert "  - SelectiveOn: invalid key nesting | selective-logic=any | position=before_char" in tested_lines
    assert "  - SelectiveOmitted: invalid key nesting | selective-logic=any | position=before_char" in tested_lines
    assert content not in tested
    assert searched == []

    lines = debug.splitlines()
    assert len(lines) == 4
    for title, detail in (("SelectiveOn", lines[2]), ("SelectiveOmitted", lines[3])):
        assert detail.startswith(f"  - {title}: ")
        assert "enabled [regex]" in detail
        assert "secondary=" not in detail
        assert "secondary-filter=off" not in detail
        assert "selective-logic=any" in detail
        assert detail.endswith(
            ", selective-logic=any, order=0, position=before_char, invalid key nesting"
        )
    assert "regex rejected" not in debug
    assert "regex error" not in debug
    assert content not in debug
    assert scanned == []
    assert store.get_lorebook(lorebook_id) == lorebook_before
    assert store.list_lorebook_entries(lorebook_id) == entries_before
    assert store.get_active_session(session_key) == session_before
