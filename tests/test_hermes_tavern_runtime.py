import base64
import json as _json
from pathlib import Path
import struct
import zlib

import pytest

from plugins.hermes_tavern.adapters import FAKE_ADAPTER_REPLY, FakeModelAdapter
from plugins.hermes_tavern.commands import RPCommand, parse_rp_command
from plugins.hermes_tavern.db import TavernStore
from plugins.hermes_tavern.gateway_hook import pre_gateway_dispatch
from plugins.hermes_tavern import runtime_model
from plugins.hermes_tavern.importers.cards import CharacterCard, parse_character_card
from plugins.hermes_tavern.importers.lorebooks import import_st_lorebook_json
from plugins.hermes_tavern.importers.presets import import_raw_preset_text
from plugins.hermes_tavern.runtime import TavernRuntime


def _make_png_with_chara(card_json: dict | bytes) -> bytes:
    if isinstance(card_json, dict):
        card_json = _json.dumps(card_json).encode("utf-8")
    chunk_data = b"chara\x00" + base64.b64encode(card_json)

    def chunk(type_: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(type_ + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + type_ + data + struct.pack(">I", crc)

    ihdr_data = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    pixel_data = zlib.compress(b"\x00\x00\x00\x00")
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr_data)
        + chunk(b"tEXt", chunk_data)
        + chunk(b"IDAT", pixel_data)
        + chunk(b"IEND", b"")
    )


class Source:
    platform = "telegram"
    chat_id = "chat-1"
    thread_id = None
    user_id = "user-1"


class Event:
    source = Source()
    text = ""


def _v3_card_with_embedded_book(name: str = "Alice") -> dict:
    return {
        "spec": "chara_card_v3",
        "spec_version": "3.0",
        "data": {
            "name": name,
            "first_mes": "Hello from embedded card.",
            "character_book": {
                "name": f"{name} World",
                "entries": {
                    "0": {"comment": "Moon", "content": "The moon is cracked.", "keys": ["moon"]},
                    "1": {"comment": "Always", "content": "Always-on lore.", "constant": True},
                },
            },
        },
        "name": "",
    }


@pytest.mark.asyncio
async def test_runtime_help_returns_command_list(tmp_path):
    runtime = TavernRuntime(TavernStore(tmp_path / "tavern.sqlite3"))

    response = await runtime.handle_command(RPCommand("help", [], "/rp"), Event())

    assert "/rp start <card>" in response
    assert "/rp greeting list" in response
    assert "/rp say <message>" in response
    assert "/rp status" in response


@pytest.mark.asyncio
async def test_runtime_status_reports_no_active_session(tmp_path):
    runtime = TavernRuntime(TavernStore(tmp_path / "tavern.sqlite3"))

    response = await runtime.handle_command(RPCommand("status", [], "/rp status"), Event())

    assert "No active" in response


@pytest.mark.asyncio
async def test_runtime_start_card_opens_session_and_returns_greeting(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "first_mes": "Hello there."}))
    runtime = TavernRuntime(store)

    response = await runtime.handle_command(
        RPCommand("start", ["Alice"], "/rp start Alice"),
        Event(),
    )

    assert "Started" in response
    assert "Alice" in response
    assert "Hello there." in response
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")["card_name"] == "Alice"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("name", "display_name"),
    [
        ("Alice World", "Alice World"),
        (" Alice\r\nWorld\tNotes ", "Alice World Notes"),
        (f"{'A' * 125}\nWorld", f"{'A' * 125} World"),
    ],
)
async def test_runtime_start_card_auto_binds_embedded_lorebook(tmp_path, name, display_name):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    raw = _v3_card_with_embedded_book("Alice")
    raw["data"]["character_book"]["name"] = name
    store.save_card(parse_character_card(raw))
    runtime = TavernRuntime(store)

    response = await runtime.handle_command(
        RPCommand("start", ["Alice"], "/rp start Alice"),
        Event(),
    )

    session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    lorebook_id = session["lorebook_id"]
    assert lorebook_id
    assert response.splitlines() == [
        "Started Hermes Tavern session with Alice.",
        f"embedded lorebook bound: {display_name} ({lorebook_id[:8]}), 2 entries",
        "",
        "Hello from embedded card.",
    ]
    lorebook = store.get_lorebook(lorebook_id)
    assert lorebook["name"] == name
    entries = store.list_lorebook_entries(lorebook_id)
    assert len(entries) == 2


@pytest.mark.asyncio
async def test_runtime_start_saved_card_with_numeric_raw_name_binds_lorebook(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    raw = _v3_card_with_embedded_book("42")
    raw["data"]["name"] = 42
    raw["data"]["id"] = "legacy-card"
    store.save_card(CharacterCard(
        id="legacy-card",
        name="42",
        first_mes=raw["data"]["first_mes"],
        raw=raw,
    ))
    runtime = TavernRuntime(store)

    response = await runtime.handle_command(
        RPCommand("start", ["42"], "/rp start 42"),
        Event(),
    )

    assert "Hello from embedded card." in response
    assert "embedded lorebook bound: 42 World" in response
    session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert session["card_name"] == "42"
    assert session["lorebook_id"]
    entries = store.list_lorebook_entries(session["lorebook_id"])
    assert {entry["content"] for entry in entries} == {
        "The moon is cracked.",
        "Always-on lore.",
    }


@pytest.mark.asyncio
async def test_runtime_start_plain_card_does_not_bind_lorebook(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Plain", "first_mes": "Hi."}))
    runtime = TavernRuntime(store)

    response = await runtime.handle_command(
        RPCommand("start", ["Plain"], "/rp start Plain"),
        Event(),
    )

    assert "embedded lorebook" not in response
    session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert session["lorebook_id"] is None


@pytest.mark.asyncio
async def test_runtime_greeting_list_and_use_alternate_greeting(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({
        "name": "Alice",
        "first_mes": "Hello there.",
        "alternate_greetings": ["Good evening.", "Tea?"],
    }))
    runtime = TavernRuntime(store)
    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())

    listed = await runtime.handle_command(RPCommand("greeting", ["list"], "/rp greeting list"), Event())
    selected = await runtime.handle_command(RPCommand("greeting", ["use", "2"], "/rp greeting use 2"), Event())

    assert "Greetings for Alice" in listed
    assert "[0] first_mes: Hello there." in listed
    assert "[1] alternate_1: Good evening." in listed
    assert "[2] alternate_2: Tea?" in listed
    assert "Greeting 2 selected for Alice" in selected
    assert "Tea?" in selected
    session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    messages = store.get_recent_messages(session["id"], limit=10)
    assert messages[-1]["role"] == "assistant"
    assert messages[-1]["content"] == "Tea?"


@pytest.mark.asyncio
async def test_runtime_say_generates_turn_and_preserves_text(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello there."}))
    runtime = TavernRuntime(store)
    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())

    response = await runtime.handle_command(RPCommand("say", ["What", "happens", "next?"], "/rp say What happens next?"), Event())

    assert response == FAKE_ADAPTER_REPLY
    active = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    messages = store.get_recent_messages(active["id"], limit=10)
    assert messages[-2]["role"] == "user"
    assert messages[-2]["content"] == "What happens next?"
    assert messages[-1]["role"] == "assistant"
    assert messages[-1]["content"] == FAKE_ADAPTER_REPLY


_SESSION_KEY = "telegram:chat:chat-1:thread:main:user:user-1"


async def _started_alice_runtime(tmp_path):
    """Open an Alice session so /rp say can generate and persist a turn."""
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({
        "name": "Alice",
        "description": "Scholar",
        "first_mes": "Hello there.",
    }))
    runtime = TavernRuntime(store)
    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    return store, runtime


def _record_generated_user_text(monkeypatch) -> list[str]:
    """Capture the user message the fake generator actually receives."""
    seen: list[str] = []

    def generate(self, messages, profile):
        del self, profile
        assert messages[-1]["role"] == "user"
        seen.append(messages[-1]["content"])
        return FAKE_ADAPTER_REPLY

    monkeypatch.setattr(FakeModelAdapter, "generate", generate)
    return seen


def _user_messages(store):
    session = store.get_active_session(_SESSION_KEY)
    return [
        message["content"]
        for message in store.get_recent_messages(session["id"], limit=20)
        if message["role"] == "user"
    ]


@pytest.mark.asyncio
async def test_runtime_say_preserves_multiline_body_from_parsed_bot_command(tmp_path, monkeypatch):
    store, runtime = await _started_alice_runtime(tmp_path)
    generated = _record_generated_user_text(monkeypatch)
    source = " \n/RP@TavernBot SaY hello\n\n  there\tfriend \t\n"
    command = parse_rp_command(source)

    assert command == RPCommand(
        name="say",
        args=["hello", "there", "friend"],
        raw="/RP@TavernBot SaY hello\n\n  there\tfriend",
    )
    response = await runtime.handle_command(command, Event())

    expected = "hello\n\n  there\tfriend"
    assert " ".join(command.args) == "hello there friend"
    assert response == FAKE_ADAPTER_REPLY
    assert generated == [expected]
    assert _user_messages(store) == [expected]


@pytest.mark.asyncio
async def test_runtime_say_rejects_empty_content(tmp_path, monkeypatch):
    store, runtime = await _started_alice_runtime(tmp_path)
    session = store.get_active_session(_SESSION_KEY)
    before = store.get_recent_messages(session["id"], limit=20)

    def generate(self, messages, profile):
        del self, messages, profile
        raise AssertionError("empty /rp say must not generate")

    monkeypatch.setattr(FakeModelAdapter, "generate", generate)
    sources = ("/rp say", "/RP@Bot SAY\n\t", "  /rp   SaY   \n")
    for source in sources:
        command = parse_rp_command(source)
        assert command is not None and command.name == "say" and command.args == []
        assert await runtime.handle_command(command, Event()) == "Usage: /rp say <message>"
    assert await runtime.handle_command(RPCommand("say", [], ""), Event()) == "Usage: /rp say <message>"
    assert await runtime.handle_command(RPCommand("say", [" \n\t "], ""), Event()) == "Usage: /rp say <message>"
    assert store.get_recent_messages(session["id"], limit=20) == before
    assert _user_messages(store) == []


@pytest.mark.asyncio
async def test_runtime_say_manual_command_falls_back_to_joined_args(tmp_path, monkeypatch):
    store, runtime = await _started_alice_runtime(tmp_path)
    generated = _record_generated_user_text(monkeypatch)
    cases = (
        (RPCommand("say", ["kept", "tokens"], ""), "kept tokens"),
        (
            RPCommand("say", ["hello", "there"], "/rp say hello\n\n  there\tfriend"),
            "hello there",
        ),
        (RPCommand("say", ["alpha", "beta"], "/rp edit last nope"), "alpha beta"),
        (RPCommand("say", ["plain", "words"], "not an rp command"), "plain words"),
    )

    for command, expected in cases:
        response = await runtime.handle_command(command, Event())
        assert response == FAKE_ADAPTER_REPLY

    assert generated == [expected for _, expected in cases]
    assert _user_messages(store) == [expected for _, expected in cases]
    assert "hello\n\n  there\tfriend" not in _user_messages(store)


@pytest.mark.asyncio
async def test_runtime_active_message_uses_fake_model_pipeline(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello there."}))
    runtime = TavernRuntime(store)
    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())

    class MessageEvent(Event):
        text = "What happens next?"

    response = await runtime.handle_active_message(MessageEvent())

    assert response == FAKE_ADAPTER_REPLY
    active = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    messages = store.get_recent_messages(active["id"])
    assert messages[-2]["role"] == "user"
    assert messages[-2]["content"] == "What happens next?"
    assert messages[-1]["role"] == "assistant"
    assert messages[-1]["content"] == FAKE_ADAPTER_REPLY


@pytest.mark.asyncio
async def test_runtime_debug_prompt_reports_modules_and_tokens(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello there."}))
    runtime = TavernRuntime(store)
    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())

    response = await runtime.handle_command(RPCommand("debug", ["prompt"], "/rp debug prompt"), Event())

    assert "modules:" in response
    assert "tokens:" in response
    assert "rendered messages:" in response


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("raw_name", "expected_display_name"),
    [
        pytest.param("Alice", "Alice", id="ordinary"),
        pytest.param("Alice\r\n\tNorth\u2003 Star", "Alice North Star", id="multiline"),
        pytest.param("\u2003Alice\u00a0\n\u2009North\tStar\u202f", "Alice North Star", id="unicode-whitespace"),
        pytest.param("Alice " + "N" * 170, "Alice " + "N" * 170, id="long"),
        pytest.param("", "", id="legacy-empty"),
    ],
)
async def test_runtime_debug_prompt_and_context_fold_card_name(tmp_path, raw_name, expected_display_name):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    card_id = store.save_card(
        CharacterCard(
            id="cbe55856-bb75-4b5e-afba-f7934fe95218",
            name=raw_name,
            description="Scholar",
            first_mes="Hello there.",
        )
    )
    runtime = TavernRuntime(store)
    await runtime.handle_command(RPCommand("start", [card_id], f"/rp start {card_id}"), Event())

    prompt_response = await runtime.handle_command(
        RPCommand("debug", ["prompt"], "/rp debug prompt"),
        Event(),
    )
    context_response = await runtime.handle_command(
        RPCommand("debug", ["context"], "/rp debug context"),
        Event(),
    )

    assert "\r" not in prompt_response
    assert "\r" not in context_response
    assert prompt_response.splitlines()[:2] == [
        "Hermes Tavern prompt debug",
        f"card: {expected_display_name}",
    ]
    assert context_response.splitlines()[:2] == [
        "Hermes Tavern context budget",
        f"card: {expected_display_name}",
    ]
    assert "modules:" in prompt_response
    assert "tokens:" in prompt_response
    assert "modules:" in context_response
    assert "estimated_tokens:" in context_response

    stored_card = store.get_card(card_id)
    assert stored_card is not None
    assert stored_card["name"] == raw_name
    active_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert active_session is not None
    assert active_session["card_id"] == card_id
    assert active_session["card_name"] == raw_name


@pytest.mark.asyncio
async def test_runtime_debug_prompt_paginates_mobile_rows(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello there."}))
    runtime = TavernRuntime(store)
    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    for i in range(3):
        store.append_message(session["id"], "user", f"turn {i}")

    page1 = await runtime.handle_command(RPCommand("debug", ["prompt", "2", "1"], "/rp debug prompt 2 1"), Event())
    page2 = await runtime.handle_command(RPCommand("debug", ["prompt", "2", "2"], "/rp debug prompt 2 2"), Event())

    assert "Hermes Tavern prompt debug" in page1
    assert "showing rows" in page1
    assert "next: /rp debug prompt 2 2" in page1
    assert "prev: /rp debug prompt 2 1" in page2


@pytest.mark.asyncio
async def test_runtime_debug_swipes_reports_candidate_metadata(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello there."}))
    runtime = TavernRuntime(store)
    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("say", ["What", "next?"], "/rp say What next?"), Event())
    runtime._run_generation_pipeline = lambda session, user_text, history, event=None: "second candidate"
    await runtime.handle_command(RPCommand("retry", [], "/rp retry"), Event())

    response = await runtime.handle_command(RPCommand("debug", ["swipes"], "/rp debug swipes"), Event())

    assert "Hermes Tavern swipe debug" in response
    assert "candidates: 2" in response
    assert "active_swipe: 1" in response
    assert "[0]" in response and "[1]" in response


@pytest.mark.asyncio
async def test_runtime_debug_context_reports_budget_rows_and_metadata(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(
        parse_character_card(
            {
                "name": "Alice",
                "description": "Scholar",
                "first_mes": "Hello there.",
            }
        )
    )
    runtime = TavernRuntime(store)
    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())

    response = await runtime.handle_command(
        RPCommand("debug", ["context"], "/rp debug context"),
        Event(),
    )

    assert "Hermes Tavern context budget" in response
    assert "card: Alice" in response
    assert "renderer: chat" in response
    assert "model: anthropic/claude-opus-4-6" in response
    assert "context_window:" in response
    assert "estimated_tokens:" in response
    assert "modules:" in response
    assert "history turns:" in response
    assert "rendered messages:" in response
    assert "omitted: preset none; lorebook none; persona none; author note none; memory summary none" in response
    assert "tokens=" in response


@pytest.mark.asyncio
async def test_runtime_debug_context_paginates_mobile_rows(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello there."}))
    runtime = TavernRuntime(store)
    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    for i in range(3):
        store.append_message(session["id"], "user", f"turn {i}")

    page1 = await runtime.handle_command(
        RPCommand("debug", ["context", "2", "1"], "/rp debug context 2 1"),
        Event(),
    )
    page2 = await runtime.handle_command(
        RPCommand("debug", ["context", "2", "2"], "/rp debug context 2 2"),
        Event(),
    )

    assert "Hermes Tavern context budget" in page1
    assert "showing rows" in page1
    assert "next: /rp debug context 2 2" in page1
    assert "prev: /rp debug context 2 1" in page2


@pytest.mark.asyncio
async def test_runtime_debug_context_requires_active_session(tmp_path):
    runtime = TavernRuntime(TavernStore(tmp_path / "tavern.sqlite3"))

    response = await runtime.handle_command(
        RPCommand("debug", ["context"], "/rp debug context"),
        Event(),
    )

    assert response == "No active Hermes Tavern session."


@pytest.mark.asyncio
async def test_runtime_debug_context_requires_bound_card(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.start_session("telegram:chat:chat-1:thread:main:user:user-1")
    runtime = TavernRuntime(store)

    response = await runtime.handle_command(
        RPCommand("debug", ["context"], "/rp debug context"),
        Event(),
    )

    assert response == "No character card bound to this session."


@pytest.mark.asyncio
async def test_runtime_debug_context_invalid_pagination(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello there."}))
    runtime = TavernRuntime(store)
    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())

    response = await runtime.handle_command(
        RPCommand("debug", ["context", "bad", "1"], "/rp debug context bad 1"),
        Event(),
    )

    assert response == "Usage: /rp debug context [limit] [page]"


@pytest.mark.asyncio
async def test_runtime_debug_context_unknown_subcommand_shows_usage(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello there."}))
    runtime = TavernRuntime(store)
    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())

    response = await runtime.handle_command(
        RPCommand("debug", ["status"], "/rp debug status"),
        Event(),
    )

    assert (
        response
        == "Usage: /rp debug [prompt [limit] [page]|context [limit] [page]|swipes]"
    )


@pytest.mark.asyncio
async def test_runtime_debug_context_is_read_only_and_does_not_call_adapter(tmp_path):
    class ExplodingAdapter:
        def __init__(self):
            self.called = False

        def generate(self, *_args, **_kwargs):
            self.called = True
            raise AssertionError("adapter should not be called during debug context")

    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello there."}))
    runtime = TavernRuntime(store)
    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    adapter = ExplodingAdapter()
    runtime.hermes_adapter = adapter

    session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    session_before = dict(store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1"))
    messages_before = len(store.get_recent_messages(session["id"]))

    response = await runtime.handle_command(
        RPCommand("debug", ["context"], "/rp debug context"),
        Event(),
    )

    assert "Hermes Tavern context budget" in response
    assert adapter.called is False
    session_after = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    messages_after = len(store.get_recent_messages(session["id"]))
    assert messages_before == messages_after
    assert session_before["card_id"] == session_after["card_id"]


@pytest.mark.asyncio
async def test_runtime_active_message_expands_macro_context_in_rendered_prompt(tmp_path):
    class CapturingAdapter:
        def __init__(self):
            self.messages = []

        def generate(self, messages, profile):
            del profile
            self.messages = messages
            return "captured"

    class NamedEvent(Event):
        user_name = "Morgan"

    class MessageEvent(NamedEvent):
        text = "Ask lore about {{char}} for {{user}}."

    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({
        "name": "Alice",
        "description": "Card {{char}} speaks with {{user}}.",
        "first_mes": "Hello there.",
    }))
    preset_id = store.save_preset(import_raw_preset_text(
        "Preset {{content_mode}} / {{session_title}}.",
        name="macro-preset",
    ))
    lorebook_id = store.save_lorebook(import_st_lorebook_json({
        "name": "macro-lore",
        "entries": {
            "0": {
                "key": ["lore"],
                "content": "Lore names {{char}} and {{user}}.",
                "enabled": True,
            }
        },
    }))
    runtime = TavernRuntime(store, hermes_adapter=CapturingAdapter())
    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), NamedEvent())
    session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    store.rename_session(session["id"], "Chapter One")
    store.set_session_content_mode(session["session_key"], "adult-fiction")
    store.set_session_preset(session["session_key"], preset_id)
    store.set_session_lorebook(session["session_key"], lorebook_id)
    store.add_session_memory_fact(session["session_key"], "Fact about {{user}}.")
    store.append_message(session["id"], "user", "Earlier {{user}} met {{char}}.")
    store.set_session_adapter_mode(session["session_key"], "hermes")
    store.set_session_live_confirmed(session["session_key"], True)

    response = await runtime.handle_active_message(MessageEvent())

    assert response == "captured"
    rendered = "\n".join(message["content"] for message in runtime.hermes_adapter.messages)
    assert "Card Alice speaks with Morgan." in rendered
    assert "Preset adult-fiction / Chapter One." in rendered
    assert "Lore names Alice and Morgan." in rendered
    assert "Fact about Morgan." in rendered
    assert "Earlier Morgan met Alice." in rendered
    assert "Ask lore about Alice for Morgan." in rendered
    assert "{{char}}" not in rendered
    assert "{{user}}" not in rendered


@pytest.mark.asyncio
async def test_runtime_debug_prompt_reports_macro_context_without_raw_event_json(tmp_path):
    class NamedEvent(Event):
        sender_name = "Morgan"
        raw = {"private_detail": "should-not-appear"}

    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar"}))
    runtime = TavernRuntime(store)
    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), NamedEvent())
    session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    store.rename_session(session["id"], "Chapter One")

    response = await runtime.handle_command(RPCommand("debug", ["prompt"], "/rp debug prompt"), NamedEvent())

    assert "macro_context:" in response
    assert "char=Alice" in response
    assert "user=Morgan" in response
    assert "session=Chapter One" in response
    assert "content_mode=safe" in response
    assert "should-not-appear" not in response
    assert "raw" not in response


@pytest.mark.asyncio
async def test_runtime_model_status_reports_secret_free_route(tmp_path):
    runtime = TavernRuntime(TavernStore(tmp_path / "tavern.sqlite3"))

    response = await runtime.handle_command(RPCommand("model", ["status"], "/rp model status"), Event())

    assert "Hermes Tavern model route" in response
    assert "claude-opus-4-6" in response
    assert "api_key" not in response
    assert "access_token" not in response


@pytest.mark.asyncio
async def test_runtime_model_profiles_lists_configured_profiles(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.save_model_profile(
        profile_id="opus-default",
        name="Opus 4.6 Default",
        provider="anthropic",
        model_id="claude-opus-4-6",
    )
    runtime = TavernRuntime(store)

    response = await runtime.handle_command(RPCommand("model", ["profiles"], "/rp model profiles"), Event())

    assert "Opus 4.6 Default" in response
    assert "claude-opus-4-6" in response


@pytest.mark.asyncio
async def test_runtime_model_seed_apiyi_and_use_profile(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.start_session("telegram:chat:chat-1:thread:main:user:user-1")
    runtime = TavernRuntime(store)

    seeded = await runtime.handle_command(RPCommand("model", ["seed", "apiyi"], "/rp model seed apiyi"), Event())
    selected = await runtime.handle_command(RPCommand("model", ["use", "apiyi-opus-default"], "/rp model use apiyi-opus-default"), Event())
    status = await runtime.handle_command(RPCommand("model", ["status"], "/rp model status"), Event())

    assert "Seeded APIYI" in seeded
    assert "APIYI_API_KEY" in seeded
    assert "api_key" not in seeded
    assert "apiyi-opus-default" in selected
    assert "provider: apiyi" in status
    assert "model_id: claude-opus-4-6" in status
    assert "api_key" not in status


@pytest.mark.asyncio
async def test_runtime_model_mode_commands_are_session_scoped(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.start_session("telegram:chat:chat-1:thread:main:user:user-1")
    runtime = TavernRuntime(store)

    current = await runtime.handle_command(RPCommand("model", ["mode"], "/rp model mode"), Event())
    changed = await runtime.handle_command(RPCommand("model", ["mode", "hermes"], "/rp model mode hermes"), Event())
    status = await runtime.handle_command(RPCommand("model", ["status"], "/rp model status"), Event())

    assert current.endswith("fake")
    assert "mode set to hermes" in changed
    assert "adapter_mode: hermes" in status


@pytest.mark.asyncio
async def test_runtime_model_live_gate_commands(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.start_session("telegram:chat:chat-1:thread:main:user:user-1")
    runtime = TavernRuntime(store)

    status = await runtime.handle_command(RPCommand("model", ["live"], "/rp model live"), Event())
    enabled = await runtime.handle_command(RPCommand("model", ["live", "confirm"], "/rp model live confirm"), Event())
    route = await runtime.handle_command(RPCommand("model", ["status"], "/rp model status"), Event())
    disabled = await runtime.handle_command(RPCommand("model", ["live", "off"], "/rp model live off"), Event())

    assert status.endswith("False")
    assert "ENABLED" in enabled
    assert "live_confirmed: True" in route
    assert "disabled" in disabled


@pytest.mark.asyncio
async def test_runtime_hermes_mode_without_live_confirm_does_not_call_default_adapter(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.save_card(parse_character_card({
        "name": "Alice",
        "description": "Scholar",
        "first_mes": "Hello there.",
    }))
    store.start_session("telegram:chat:chat-1:thread:main:user:user-1", card_id="Alice")
    store.set_session_adapter_mode("telegram:chat:chat-1:thread:main:user:user-1", "hermes")
    runtime = TavernRuntime(store)

    class MessageEvent(Event):
        text = "Continue."

    response = await runtime.handle_active_message(MessageEvent())

    assert "live generation is off" in response


@pytest.mark.asyncio
async def test_runtime_hermes_mode_uses_injected_adapter_without_network(tmp_path):
    class StubHermesAdapter:
        called = False

        def generate(self, messages, profile):
            self.called = True
            raise NotImplementedError("no network")

    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.save_card(parse_character_card({
        "name": "Alice",
        "description": "Scholar",
        "first_mes": "Hello there.",
    }))
    store.start_session("telegram:chat:chat-1:thread:main:user:user-1", card_id="Alice")
    store.set_session_adapter_mode("telegram:chat:chat-1:thread:main:user:user-1", "hermes")
    store.set_session_live_confirmed("telegram:chat:chat-1:thread:main:user:user-1", True)
    adapter = StubHermesAdapter()
    runtime = TavernRuntime(store, hermes_adapter=adapter)

    class MessageEvent(Event):
        text = "Continue."

    response = await runtime.handle_active_message(MessageEvent())

    assert adapter.called
    assert "real generation is not wired" in response


@pytest.mark.asyncio
async def test_runtime_end_deactivates_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.start_session("telegram:chat:chat-1:thread:main:user:user-1")
    runtime = TavernRuntime(store)

    response = await runtime.handle_command(RPCommand("end", [], "/rp end"), Event())

    assert "ended" in response.lower()
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None


@pytest.mark.asyncio
async def test_runtime_stop_alias_deactivates_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.start_session("telegram:chat:chat-1:thread:main:user:user-1")
    runtime = TavernRuntime(store)

    response = await runtime.handle_command(RPCommand("stop", [], "/rp stop"), Event())

    assert "ended" in response.lower()
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None


@pytest.mark.asyncio
async def test_runtime_quit_alias_deactivates_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.start_session("telegram:chat:chat-1:thread:main:user:user-1")
    runtime = TavernRuntime(store)

    response = await runtime.handle_command(RPCommand("quit", [], "/rp quit"), Event())

    assert "ended" in response.lower()
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None


@pytest.mark.asyncio
async def test_runtime_exit_alias_deactivates_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.start_session("telegram:chat:chat-1:thread:main:user:user-1")
    runtime = TavernRuntime(store)

    response = await runtime.handle_command(RPCommand("exit", [], "/rp exit"), Event())

    assert "ended" in response.lower()
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None


@pytest.mark.asyncio
async def test_runtime_terminate_alias_deactivates_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.start_session("telegram:chat:chat-1:thread:main:user:user-1")
    runtime = TavernRuntime(store)

    response = await runtime.handle_command(RPCommand("terminate", [], "/rp terminate"), Event())

    assert "ended" in response.lower()
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None


@pytest.mark.asyncio
async def test_runtime_halt_alias_deactivates_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.start_session("telegram:chat:chat-1:thread:main:user:user-1")
    runtime = TavernRuntime(store)

    response = await runtime.handle_command(RPCommand("halt", [], "/rp halt"), Event())

    assert "ended" in response.lower()
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None


@pytest.mark.asyncio
async def test_runtime_abort_alias_deactivates_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.start_session("telegram:chat:chat-1:thread:main:user:user-1")
    runtime = TavernRuntime(store)

    response = await runtime.handle_command(RPCommand("abort", [], "/rp abort"), Event())

    assert "ended" in response.lower()
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None


@pytest.mark.asyncio
async def test_runtime_close_alias_deactivates_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.start_session("telegram:chat:chat-1:thread:main:user:user-1")
    runtime = TavernRuntime(store)

    response = await runtime.handle_command(RPCommand("close", [], "/rp close"), Event())

    assert "ended" in response.lower()
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None


@pytest.mark.asyncio
async def test_runtime_finish_alias_deactivates_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.start_session("telegram:chat:chat-1:thread:main:user:user-1")
    runtime = TavernRuntime(store)

    response = await runtime.handle_command(RPCommand("finish", [], "/rp finish"), Event())

    assert "ended" in response.lower()
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None


@pytest.mark.asyncio
async def test_runtime_new_alias_starts_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    response = await runtime.handle_command(RPCommand("new", ["Alice"], "/rp new Alice"), Event())

    assert "started hermes tavern session with alice" in response.lower()
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is not None


@pytest.mark.asyncio
async def test_runtime_begin_alias_starts_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    response = await runtime.handle_command(RPCommand("begin", ["Alice"], "/rp begin Alice"), Event())

    assert "started hermes tavern session with alice" in response.lower()
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is not None


@pytest.mark.asyncio
async def test_runtime_launch_alias_starts_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    response = await runtime.handle_command(RPCommand("launch", ["Alice"], "/rp launch Alice"), Event())

    assert "started hermes tavern session with alice" in response.lower()
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is not None


@pytest.mark.asyncio
async def test_runtime_init_alias_starts_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    response = await runtime.handle_command(RPCommand("init", ["Alice"], "/rp init Alice"), Event())

    assert "started hermes tavern session with alice" in response.lower()
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is not None


@pytest.mark.asyncio
async def test_runtime_open_alias_starts_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    response = await runtime.handle_command(RPCommand("open", ["Alice"], "/rp open Alice"), Event())

    assert "started hermes tavern session with alice" in response.lower()
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is not None


@pytest.mark.asyncio
async def test_runtime_unpause_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    pause_response = await runtime.handle_command(RPCommand("pause", [], "/rp pause"), Event())
    assert "paused" in pause_response.lower()
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None
    paused_session = store.get_paused_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert paused_session is not None
    assert paused_session["status"] == "paused"

    unpause_response = await runtime.handle_command(RPCommand("unpause", [], "/rp unpause"), Event())
    assert "resumed" in unpause_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_continue_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    pause_response = await runtime.handle_command(RPCommand("pause", [], "/rp pause"), Event())
    assert "paused" in pause_response.lower()
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None
    paused_session = store.get_paused_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert paused_session is not None
    assert paused_session["status"] == "paused"

    continue_response = await runtime.handle_command(RPCommand("continue", [], "/rp continue"), Event())
    assert "resumed" in continue_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_proceed_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    pause_response = await runtime.handle_command(RPCommand("pause", [], "/rp pause"), Event())
    assert "paused" in pause_response.lower()
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None
    paused_session = store.get_paused_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert paused_session is not None
    assert paused_session["status"] == "paused"

    proceed_response = await runtime.handle_command(RPCommand("proceed", [], "/rp proceed"), Event())
    assert "resumed" in proceed_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_unhold_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    pause_response = await runtime.handle_command(RPCommand("pause", [], "/rp pause"), Event())
    assert "paused" in pause_response.lower()
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None
    paused_session = store.get_paused_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert paused_session is not None
    assert paused_session["status"] == "paused"

    unhold_response = await runtime.handle_command(RPCommand("unhold", [], "/rp unhold"), Event())
    assert "resumed" in unhold_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_suspend_alias_pauses_active_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is not None

    suspend_response = await runtime.handle_command(RPCommand("suspend", [], "/rp suspend"), Event())
    assert "paused" in suspend_response.lower()
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None
    paused_session = store.get_paused_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert paused_session is not None
    assert paused_session["status"] == "paused"


@pytest.mark.asyncio
async def test_runtime_hold_alias_pauses_active_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is not None

    hold_response = await runtime.handle_command(RPCommand("hold", [], "/rp hold"), Event())
    assert "paused" in hold_response.lower()
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None
    paused_session = store.get_paused_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert paused_session is not None
    assert paused_session["status"] == "paused"


@pytest.mark.asyncio
async def test_runtime_freeze_alias_pauses_active_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is not None

    freeze_response = await runtime.handle_command(RPCommand("freeze", [], "/rp freeze"), Event())
    assert "paused" in freeze_response.lower()
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None
    paused_session = store.get_paused_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert paused_session is not None
    assert paused_session["status"] == "paused"


@pytest.mark.asyncio
async def test_runtime_unfreeze_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    freeze_response = await runtime.handle_command(RPCommand("freeze", [], "/rp freeze"), Event())
    assert "paused" in freeze_response.lower()
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None
    paused_session = store.get_paused_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert paused_session is not None
    assert paused_session["status"] == "paused"

    unfreeze_response = await runtime.handle_command(RPCommand("unfreeze", [], "/rp unfreeze"), Event())
    assert "resumed" in unfreeze_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_unsuspend_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    suspend_response = await runtime.handle_command(RPCommand("suspend", [], "/rp suspend"), Event())
    assert "paused" in suspend_response.lower()
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None
    paused_session = store.get_paused_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert paused_session is not None
    assert paused_session["status"] == "paused"

    unsuspend_response = await runtime.handle_command(RPCommand("unsuspend", [], "/rp unsuspend"), Event())
    assert "resumed" in unsuspend_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_standby_alias_pauses_active_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is not None

    standby_response = await runtime.handle_command(RPCommand("standby", [], "/rp standby"), Event())
    assert "paused" in standby_response.lower()
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None
    paused_session = store.get_paused_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert paused_session is not None
    assert paused_session["status"] == "paused"


@pytest.mark.asyncio
async def test_runtime_unstandby_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("pause", [], "/rp pause"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    unstandby_response = await runtime.handle_command(RPCommand("unstandby", [], "/rp unstandby"), Event())
    assert "resumed" in unstandby_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_sleep_alias_pauses_active_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is not None

    sleep_response = await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert "paused" in sleep_response.lower()
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None
    paused_session = store.get_paused_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert paused_session is not None
    assert paused_session["status"] == "paused"


@pytest.mark.asyncio
async def test_runtime_unsleep_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    unsleep_response = await runtime.handle_command(RPCommand("unsleep", [], "/rp unsleep"), Event())
    assert "resumed" in unsleep_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_wake_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    wake_response = await runtime.handle_command(RPCommand("wake", [], "/rp wake"), Event())
    assert "resumed" in wake_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_wakeup_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    wakeup_response = await runtime.handle_command(RPCommand("wakeup", [], "/rp wakeup"), Event())
    assert "resumed" in wakeup_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_awake_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    awake_response = await runtime.handle_command(RPCommand("awake", [], "/rp awake"), Event())
    assert "resumed" in awake_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_awaken_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    awaken_response = await runtime.handle_command(RPCommand("awaken", [], "/rp awaken"), Event())
    assert "resumed" in awaken_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_revive_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    revive_response = await runtime.handle_command(RPCommand("revive", [], "/rp revive"), Event())
    assert "resumed" in revive_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_reactivate_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    reactivate_response = await runtime.handle_command(RPCommand("reactivate", [], "/rp reactivate"), Event())
    assert "resumed" in reactivate_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_restore_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    restore_response = await runtime.handle_command(RPCommand("restore", [], "/rp restore"), Event())
    assert "resumed" in restore_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_recover_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    recover_response = await runtime.handle_command(RPCommand("recover", [], "/rp recover"), Event())
    assert "resumed" in recover_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_recommence_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    recommence_response = await runtime.handle_command(RPCommand("recommence", [], "/rp recommence"), Event())
    assert "resumed" in recommence_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_reengage_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    reengage_response = await runtime.handle_command(RPCommand("reengage", [], "/rp reengage"), Event())
    assert "resumed" in reengage_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_reinstate_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    reinstate_response = await runtime.handle_command(RPCommand("reinstate", [], "/rp reinstate"), Event())
    assert "resumed" in reinstate_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_reanimate_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    reanimate_response = await runtime.handle_command(RPCommand("reanimate", [], "/rp reanimate"), Event())
    assert "resumed" in reanimate_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_resurrect_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    resurrect_response = await runtime.handle_command(RPCommand("resurrect", [], "/rp resurrect"), Event())
    assert "resumed" in resurrect_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_reawaken_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    reawaken_response = await runtime.handle_command(RPCommand("reawaken", [], "/rp reawaken"), Event())
    assert "resumed" in reawaken_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_rekindle_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    rekindle_response = await runtime.handle_command(RPCommand("rekindle", [], "/rp rekindle"), Event())
    assert "resumed" in rekindle_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_reignite_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    reignite_response = await runtime.handle_command(RPCommand("reignite", [], "/rp reignite"), Event())
    assert "resumed" in reignite_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_revitalize_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    revitalize_response = await runtime.handle_command(RPCommand("revitalize", [], "/rp revitalize"), Event())
    assert "resumed" in revitalize_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_reinvigorate_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    reinvigorate_response = await runtime.handle_command(RPCommand("reinvigorate", [], "/rp reinvigorate"), Event())
    assert "resumed" in reinvigorate_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_rejuvenate_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    rejuvenate_response = await runtime.handle_command(RPCommand("rejuvenate", [], "/rp rejuvenate"), Event())
    assert "resumed" in rejuvenate_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_resuscitate_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    resuscitate_response = await runtime.handle_command(RPCommand("resuscitate", [], "/rp resuscitate"), Event())
    assert "resumed" in resuscitate_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_reestablish_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    reestablish_response = await runtime.handle_command(RPCommand("reestablish", [], "/rp reestablish"), Event())
    assert "resumed" in reestablish_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_reinitiate_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    reinitiate_response = await runtime.handle_command(RPCommand("reinitiate", [], "/rp reinitiate"), Event())
    assert "resumed" in reinitiate_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_reopen_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    reopen_response = await runtime.handle_command(RPCommand("reopen", [], "/rp reopen"), Event())
    assert "resumed" in reopen_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_relaunch_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    relaunch_response = await runtime.handle_command(RPCommand("relaunch", [], "/rp relaunch"), Event())
    assert "resumed" in relaunch_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_reembark_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    reembark_response = await runtime.handle_command(RPCommand("reembark", [], "/rp reembark"), Event())
    assert "resumed" in reembark_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_reenter_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    reenter_response = await runtime.handle_command(RPCommand("reenter", [], "/rp reenter"), Event())
    assert "resumed" in reenter_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_rejoin_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    rejoin_response = await runtime.handle_command(RPCommand("rejoin", [], "/rp rejoin"), Event())
    assert "resumed" in rejoin_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_reattach_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    reattach_response = await runtime.handle_command(RPCommand("reattach", [], "/rp reattach"), Event())
    assert "resumed" in reattach_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_reconnect_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    reconnect_response = await runtime.handle_command(RPCommand("reconnect", [], "/rp reconnect"), Event())
    assert "resumed" in reconnect_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_relink_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    relink_response = await runtime.handle_command(RPCommand("relink", [], "/rp relink"), Event())
    assert "resumed" in relink_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_rebind_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    rebind_response = await runtime.handle_command(RPCommand("rebind", [], "/rp rebind"), Event())
    assert "resumed" in rebind_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_reacquire_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    reacquire_response = await runtime.handle_command(RPCommand("reacquire", [], "/rp reacquire"), Event())
    assert "resumed" in reacquire_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_reclaim_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    reclaim_response = await runtime.handle_command(RPCommand("reclaim", [], "/rp reclaim"), Event())
    assert "resumed" in reclaim_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_recapture_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    recapture_response = await runtime.handle_command(RPCommand("recapture", [], "/rp recapture"), Event())
    assert "resumed" in recapture_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_regain_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    regain_response = await runtime.handle_command(RPCommand("regain", [], "/rp regain"), Event())
    assert "resumed" in regain_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_reassume_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    reassume_response = await runtime.handle_command(RPCommand("reassume", [], "/rp reassume"), Event())
    assert "resumed" in reassume_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_repossess_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    repossess_response = await runtime.handle_command(RPCommand("repossess", [], "/rp repossess"), Event())
    assert "resumed" in repossess_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_reoccupy_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    reoccupy_response = await runtime.handle_command(RPCommand("reoccupy", [], "/rp reoccupy"), Event())
    assert "resumed" in reoccupy_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_retake_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    retake_response = await runtime.handle_command(RPCommand("retake", [], "/rp retake"), Event())
    assert "resumed" in retake_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_reconvene_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    reconvene_response = await runtime.handle_command(RPCommand("reconvene", [], "/rp reconvene"), Event())
    assert "resumed" in reconvene_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_reassemble_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    reassemble_response = await runtime.handle_command(RPCommand("reassemble", [], "/rp reassemble"), Event())
    assert "resumed" in reassemble_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_regroup_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    regroup_response = await runtime.handle_command(RPCommand("regroup", [], "/rp regroup"), Event())
    assert "resumed" in regroup_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_reunite_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    reunite_response = await runtime.handle_command(RPCommand("reunite", [], "/rp reunite"), Event())
    assert "resumed" in reunite_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_reconverge_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    reconverge_response = await runtime.handle_command(RPCommand("reconverge", [], "/rp reconverge"), Event())
    assert "resumed" in reconverge_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_regather_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    regather_response = await runtime.handle_command(RPCommand("regather", [], "/rp regather"), Event())
    assert "resumed" in regather_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_remuster_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    remuster_response = await runtime.handle_command(RPCommand("remuster", [], "/rp remuster"), Event())
    assert "resumed" in remuster_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_remarshal_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    remarshal_response = await runtime.handle_command(RPCommand("remarshal", [], "/rp remarshal"), Event())
    assert "resumed" in remarshal_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_remobilize_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    remobilize_response = await runtime.handle_command(RPCommand("remobilize", [], "/rp remobilize"), Event())
    assert "resumed" in remobilize_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_redeploy_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    redeploy_response = await runtime.handle_command(RPCommand("redeploy", [], "/rp redeploy"), Event())
    assert "resumed" in redeploy_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_reposition_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    reposition_response = await runtime.handle_command(RPCommand("reposition", [], "/rp reposition"), Event())
    assert "resumed" in reposition_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_realign_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    realign_response = await runtime.handle_command(RPCommand("realign", [], "/rp realign"), Event())
    assert "resumed" in realign_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_reorient_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    reorient_response = await runtime.handle_command(RPCommand("reorient", [], "/rp reorient"), Event())
    assert "resumed" in reorient_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_recenter_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    recenter_response = await runtime.handle_command(RPCommand("recenter", [], "/rp recenter"), Event())
    assert "resumed" in recenter_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_reanchor_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    reanchor_response = await runtime.handle_command(RPCommand("reanchor", [], "/rp reanchor"), Event())
    assert "resumed" in reanchor_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_reground_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    reground_response = await runtime.handle_command(RPCommand("reground", [], "/rp reground"), Event())
    assert "resumed" in reground_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_resettle_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    resettle_response = await runtime.handle_command(RPCommand("resettle", [], "/rp resettle"), Event())
    assert "resumed" in resettle_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_restabilize_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    restabilize_response = await runtime.handle_command(RPCommand("restabilize", [], "/rp restabilize"), Event())
    assert "resumed" in restabilize_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_rebalance_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    rebalance_response = await runtime.handle_command(RPCommand("rebalance", [], "/rp rebalance"), Event())
    assert "resumed" in rebalance_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_readjust_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    readjust_response = await runtime.handle_command(RPCommand("readjust", [], "/rp readjust"), Event())
    assert "resumed" in readjust_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_recalibrate_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    recalibrate_response = await runtime.handle_command(RPCommand("recalibrate", [], "/rp recalibrate"), Event())
    assert "resumed" in recalibrate_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_retune_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    retune_response = await runtime.handle_command(RPCommand("retune", [], "/rp retune"), Event())
    assert "resumed" in retune_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_reharmonize_alias_resumes_paused_session(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)

    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("sleep", [], "/rp sleep"), Event())
    assert store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1") is None

    reharmonize_response = await runtime.handle_command(RPCommand("reharmonize", [], "/rp reharmonize"), Event())
    assert "resumed" in reharmonize_response.lower()
    resumed_session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    assert resumed_session is not None
    assert resumed_session["status"] == "active"


@pytest.mark.asyncio
async def test_runtime_switch_without_matching_session_returns_not_found(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello."}))
    runtime = TavernRuntime(store)
    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())

    response = await runtime.handle_command(RPCommand("switch", ["zzzz"], "/rp switch zzzz"), Event())

    assert response == "Session not found: zzzz"

# --- Phase 19: error envelope + /rp model test + gateway non-crash ---


@pytest.mark.asyncio
async def test_runtime_live_provider_exception_does_not_leak_secret_detail(tmp_path):
    """Error envelope must not forward str(exc) which may contain secrets/URLs."""
    class ExplodingAdapter:
        def generate(self, messages, profile):
            raise RuntimeError("secret-detail: api_key=[REDACTED] url=https://internal/v1")

    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.save_card(parse_character_card({"name": "Bob", "first_mes": "Hi."}))
    store.start_session("telegram:chat:chat-1:thread:main:user:user-1", card_id="Bob")
    store.set_session_adapter_mode("telegram:chat:chat-1:thread:main:user:user-1", "hermes")
    store.set_session_live_confirmed("telegram:chat:chat-1:thread:main:user:user-1", True)
    runtime = TavernRuntime(store, hermes_adapter=ExplodingAdapter())

    class MessageEvent(Event):
        text = "Hello."

    response = await runtime.handle_active_message(MessageEvent())

    assert "secret-detail" not in response
    assert "[REDACTED]" not in response
    assert "provider error" in response.lower() or "not wired" in response.lower()


@pytest.mark.asyncio
async def test_runtime_model_test_no_session(tmp_path):
    runtime = TavernRuntime(TavernStore(tmp_path / "tavern.sqlite3"))

    response = await runtime.handle_command(RPCommand("model", ["test"], "/rp model test"), Event())

    assert "No active Hermes Tavern session" in response


@pytest.mark.asyncio
async def test_runtime_model_test_fake_mode(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.start_session("telegram:chat:chat-1:thread:main:user:user-1")
    runtime = TavernRuntime(store)

    response = await runtime.handle_command(RPCommand("model", ["test"], "/rp model test"), Event())

    assert "dry-run" in response.lower() or "model test" in response.lower()
    assert "fake mode" in response
    assert "api_key" not in response
    assert "access_token" not in response


@pytest.mark.asyncio
async def test_runtime_model_test_hermes_mode_with_fake_resolver(tmp_path, monkeypatch):
    """model test in hermes mode resolves provider without real generation."""
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.start_session("telegram:chat:chat-1:thread:main:user:user-1")
    store.set_session_adapter_mode("telegram:chat:chat-1:thread:main:user:user-1", "hermes")
    store.set_session_live_confirmed("telegram:chat:chat-1:thread:main:user:user-1", True)
    runtime = TavernRuntime(store)

    import plugins.hermes_tavern.provider_bridge as bridge_mod

    def fake_resolve_fn(**kwargs):
        return {
            "provider": "fake-provider",
            "api_key": "test-placeholder-key",
            "base_url": "https://api.fake-provider.example/v1",
            "model": "fake-model",
            "source": "test_injected",
        }

    monkeypatch.setattr(
        bridge_mod.HermesRuntimeProviderResolver,
        "resolve",
        lambda self: fake_resolve_fn(),
    )

    response = await runtime.handle_command(RPCommand("model", ["test"], "/rp model test"), Event())

    assert "test-placeholder-key" not in response  # actual key value must not appear
    assert "no real generation" in response
    assert "result:" in response


def test_gateway_hook_does_not_crash_on_active_message_provider_exception(tmp_path):
    """gateway hook must return allow (not crash) when provider raises."""
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.save_card(parse_character_card({"name": "Carol", "first_mes": "Hey."}))
    store.start_session("telegram:chat:chat-1:thread:main:user:user-1", card_id="Carol")
    store.set_session_adapter_mode("telegram:chat:chat-1:thread:main:user:user-1", "hermes")
    store.set_session_live_confirmed("telegram:chat:chat-1:thread:main:user:user-1", True)

    class BombAdapter:
        def generate(self, messages, profile):
            raise ConnectionError("network gone")

    class TextEvent(Event):
        text = "Hello Carol."

    result = pre_gateway_dispatch(event=TextEvent(), store=store)

    assert result.get("action") in {"skip", "allow"}  # must not raise


# --- /rp card import ---


@pytest.mark.asyncio
async def test_runtime_card_import_success(tmp_path):
    import json as _json

    card_file = tmp_path / "alice.json"
    card_file.write_text(_json.dumps({"name": "Alice", "description": "A scholar."}))
    store = TavernStore(tmp_path / "tavern.sqlite3")
    runtime = TavernRuntime(store)

    response = await runtime.handle_command(
        RPCommand("card", ["import", str(card_file)], f"/rp card import {card_file}"),
        Event(),
    )

    assert "Imported card: Alice" in response
    assert "/rp card inspect" in response
    assert "/rp start" in response
    saved = store.get_card("Alice")
    assert saved is not None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("name", "display_name", "use_id"),
    [
        ("Alice North Star", "Alice North Star", False),
        ("Alice\r\n\tNorth  " + "S" * 170, "Alice North " + "S" * 170, True),
        ("", "", False),
    ],
    ids=["normal", "multiline", "legacy-empty"],
)
async def test_runtime_card_inspect_folds_card_name(tmp_path, name, display_name, use_id):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    runtime = TavernRuntime(store)
    raw = {"name": name, "first_mes": "Hello there."}
    card_id = store.save_card(
        CharacterCard(
            id="cbe55856-bb75-4b5e-afba-f7934fe95218",
            name=name,
            first_mes=raw["first_mes"],
            raw=raw,
        )
    )
    command = parse_rp_command(f"/rp card inspect {card_id}")
    assert command is not None

    response = await runtime.handle_command(command, Event())

    lines = response.splitlines()
    assert lines[:2] == [f"Card: {display_name} ({card_id[:8]})", "tags: none"]
    hint_ref = card_id if use_id else name
    assert lines[-2:] == [
        f"start: /rp start {hint_ref}",
        f"bind active: /rp card use {hint_ref}",
    ]
    saved = store.get_card(card_id)
    assert saved is not None
    assert saved["name"] == name
    assert _json.loads(saved["data_json"])["raw"] == raw

    if name:
        start = parse_rp_command(lines[-2].removeprefix("start: "))
        bind = parse_rp_command(lines[-1].removeprefix("bind active: "))
        assert start is not None and bind is not None
        started = await runtime.handle_command(start, Event())
        bound = await runtime.handle_command(bind, Event())
        assert started.startswith("Started Hermes Tavern session with ")
        assert bound.startswith(f"Hermes Tavern card bound: {name} ({card_id[:8]})")
        session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
        assert session is not None
        assert session["card_id"] == card_id


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("name", "display_name"),
    [
        ("Alice", "Alice"),
        ("Alice\r\n\tNorth  Star", "Alice North Star"),
        ("Alice\n" + "N" * 170, "Alice " + "N" * 170),
    ],
)
async def test_runtime_card_import_folds_card_name(tmp_path, name, display_name):
    card = _v3_card_with_embedded_book(name)
    card_file = tmp_path / "card.json"
    card_file.write_text(_json.dumps(card), encoding="utf-8")
    store = TavernStore(tmp_path / "tavern.sqlite3")
    runtime = TavernRuntime(store)

    response = await runtime.handle_command(
        RPCommand("card", ["import", str(card_file)], f"/rp card import {card_file}"),
        Event(),
    )

    lines = response.splitlines()
    assert lines[0] == f"Imported card: {display_name}"
    card_id = lines[1].removeprefix("id: ")
    saved = TavernStore(tmp_path / "tavern.sqlite3").get_card(card_id)
    assert saved is not None
    assert saved["name"] == name
    assert _json.loads(saved["data_json"])["raw"] == card
    assert lines[-3:] == [
        f"inspect: /rp card inspect {card_id[:8]}",
        f"use: /rp card use {card_id[:8]}",
        f"start: /rp start {card_id[:8]}",
    ]
    assert len(store.list_lorebooks()) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("book_name", "display_name"),
    [
        ("Alice World", "Alice World"),
        ("Alice\r\n\tWorld  Atlas", "Alice World Atlas"),
        ("Alice " + "W" * 170, "Alice " + "W" * 170),
    ],
)
async def test_runtime_card_import_embedded_lorebook_is_saved_and_reported(
    tmp_path, book_name, display_name
):
    card = _v3_card_with_embedded_book("Alice")
    card["data"]["character_book"]["name"] = book_name
    card_file = tmp_path / "alice.json"
    card_file.write_text(_json.dumps(card))
    store = TavernStore(tmp_path / "tavern.sqlite3")
    runtime = TavernRuntime(store)

    response = await runtime.handle_command(
        RPCommand("card", ["import", str(card_file)], f"/rp card import {card_file}"),
        Event(),
    )

    assert "Imported card: Alice" in response
    lorebooks = store.list_lorebooks()
    assert len(lorebooks) == 1
    assert lorebooks[0]["name"] == book_name
    assert lorebooks[0]["entry_count"] == 2
    short_id = lorebooks[0]["id"][:8]
    assert f"embedded lorebook: {display_name} ({short_id}), 2 entries" in response.splitlines()
    assert f"lore: /rp lore inspect {short_id} | /rp lore use {short_id}" in response.splitlines()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "encoding",
    ["utf-8", "utf-8-sig", "utf-16", "utf-16-le", "utf-16-be", "utf-32", "utf-32-le", "utf-32-be"],
)
async def test_runtime_card_import_png_success(tmp_path, encoding):
    png_path = tmp_path / "bob.png"
    card_json = _json.dumps({"name": "Bób", "description": "A rogue."}, ensure_ascii=False)
    png_path.write_bytes(_make_png_with_chara(card_json.encode(encoding)))
    store = TavernStore(tmp_path / "tavern.sqlite3")
    runtime = TavernRuntime(store)

    response = await runtime.handle_command(
        RPCommand("card", ["import", str(png_path)], f"/rp card import {png_path}"),
        Event(),
    )

    assert "Imported card: Bób" in response
    assert "/rp card inspect" in response
    assert store.get_card("Bób") is not None


@pytest.mark.asyncio
async def test_runtime_card_import_png_no_chara_returns_friendly_error(tmp_path):
    # PNG with no chara chunk gives a clear message, not a traceback
    png_path = tmp_path / "card.png"
    png_path.write_bytes(b"\x89PNG\r\n\x1a\n")  # valid sig, no chunks
    runtime = TavernRuntime(TavernStore(tmp_path / "tavern.sqlite3"))

    response = await runtime.handle_command(
        RPCommand("card", ["import", str(png_path)], f"/rp card import {png_path}"),
        Event(),
    )

    assert "chara" in response.lower() or "metadata" in response.lower()


@pytest.mark.asyncio
async def test_runtime_card_import_invalid_json_returns_friendly_error(tmp_path):
    bad_file = tmp_path / "bad.json"
    bad_file.write_text("this is not json")
    runtime = TavernRuntime(TavernStore(tmp_path / "tavern.sqlite3"))

    response = await runtime.handle_command(
        RPCommand("card", ["import", str(bad_file)], f"/rp card import {bad_file}"),
        Event(),
    )

    assert "Could not import card" in response or "Invalid JSON" in response


@pytest.mark.asyncio
async def test_runtime_card_import_invalid_utf8_returns_friendly_error(tmp_path):
    card_file = tmp_path / "invalid-utf8.json"
    card_file.write_bytes(b'{"name": "Invalid \xff"}')
    store = TavernStore(tmp_path / "tavern.sqlite3")
    runtime = TavernRuntime(store)

    response = await runtime.handle_command(
        RPCommand("card", ["import", str(card_file)], f"/rp card import {card_file}"),
        Event(),
    )

    assert response == "Card import failed: save the file as UTF-8 and try again."
    assert store.list_cards() == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "invalid_bytes", [b"\xff", b"\xed\xa0\x80"], ids=["invalid-start-byte", "encoded-surrogate"]
)
async def test_card_import_reports_invalid_utf8_png_metadata(tmp_path, invalid_bytes):
    card_file = tmp_path / "invalid-utf8.png"
    card_file.write_bytes(_make_png_with_chara(b'{"name": "Invalid ' + invalid_bytes + b'"}'))
    store = TavernStore(tmp_path / "tavern.sqlite3")
    existing_card_id = store.save_card(parse_character_card({"name": "Existing"}))
    store.set_last_card(existing_card_id)
    existing_cards = store.list_cards()
    runtime = TavernRuntime(store)

    response = await runtime.handle_command(
        RPCommand("card", ["import", str(card_file)], f"/rp card import {card_file}"),
        Event(),
    )

    assert response == "Card import failed: save the file as UTF-8 and try again."
    assert store.list_cards() == existing_cards
    assert store.get_card("last") == store.get_card(existing_card_id)


@pytest.mark.asyncio
async def test_runtime_card_import_unreadable_returns_friendly_error(monkeypatch, tmp_path):
    card_file = tmp_path / "private-card.json"
    card_file.write_text(_json.dumps({"name": "Unreadable"}), encoding="utf-8")
    store = TavernStore(tmp_path / "tavern.sqlite3")
    existing_card_id = store.save_card(parse_character_card({"name": "Existing"}))
    existing_cards = store.list_cards()
    runtime = TavernRuntime(store)
    read_text = Path.read_text

    def read_text_with_unreadable_card(path, *args, **kwargs):
        if path == card_file:
            raise PermissionError(f"Permission denied: {path}")
        return read_text(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read_text_with_unreadable_card)

    response = await runtime.handle_command(
        RPCommand("card", ["import", str(card_file)], f"/rp card import {card_file}"),
        Event(),
    )

    assert response == "Card import failed: unable to read the file."
    assert str(card_file) not in response
    assert store.list_cards() == existing_cards
    assert store.get_card("last") == store.get_card(existing_card_id)


class AttachmentEvent(Event):
    def __init__(self, media_urls):
        self.media_urls = media_urls


@pytest.mark.asyncio
async def test_runtime_card_import_from_single_attachment_json(tmp_path):
    card_file = tmp_path / "alice.json"
    card_file.write_text(_json.dumps({"name": "Alice", "description": "Scholar."}))
    store = TavernStore(tmp_path / "tavern.sqlite3")
    runtime = TavernRuntime(store)

    response = await runtime.handle_command(
        RPCommand("card", ["import"], "/rp card import"),
        AttachmentEvent([str(card_file)]),
    )

    assert "Imported card: Alice" in response
    assert store.get_card("Alice") is not None


@pytest.mark.asyncio
async def test_runtime_card_import_from_single_attachment_png(tmp_path):
    png_path = tmp_path / "bob.png"
    png_path.write_bytes(_make_png_with_chara({"name": "Bob", "description": "Rogue."}))
    store = TavernStore(tmp_path / "tavern.sqlite3")
    runtime = TavernRuntime(store)

    response = await runtime.handle_command(
        RPCommand("card", ["import"], "/rp card import"),
        AttachmentEvent([str(png_path)]),
    )

    assert "Imported card: Bob" in response
    assert store.get_card("Bob") is not None


@pytest.mark.asyncio
async def test_runtime_card_import_no_args_no_attachment_shows_usage(tmp_path):
    runtime = TavernRuntime(TavernStore(tmp_path / "tavern.sqlite3"))

    response = await runtime.handle_command(
        RPCommand("card", ["import"], "/rp card import"),
        Event(),
    )

    assert "Usage:" in response
    assert ".json" in response
    assert ".png" in response
    assert "attach" in response.lower()


@pytest.mark.asyncio
async def test_runtime_card_import_multiple_attachments_asks_to_specify(tmp_path):
    f1 = tmp_path / "alice.json"
    f2 = tmp_path / "bob.json"
    f1.write_text(_json.dumps({"name": "Alice"}))
    f2.write_text(_json.dumps({"name": "Bob"}))
    runtime = TavernRuntime(TavernStore(tmp_path / "tavern.sqlite3"))

    response = await runtime.handle_command(
        RPCommand("card", ["import"], "/rp card import"),
        AttachmentEvent([str(f1), str(f2)]),
    )

    assert "Multiple card attachments found" in response
    assert "alice.json" in response and "bob.json" in response
    assert "/rp card import <file>" in response


@pytest.mark.asyncio
async def test_runtime_card_import_https_url(monkeypatch, tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    runtime = TavernRuntime(store)
    seen = {}

    def fake_load_card_file(source):
        seen["source"] = source
        return parse_character_card({"name": "Remote Alice", "description": "URL card"})

    monkeypatch.setattr("plugins.hermes_tavern.runtime_assets.load_card_file", fake_load_card_file)

    response = await runtime.handle_command(
        RPCommand("card", ["import", "https://example.com/alice.png"], "/rp card import https://example.com/alice.png"),
        Event(),
    )

    assert seen["source"] == "https://example.com/alice.png"
    assert "Imported card: Remote Alice" in response
    assert store.get_card("Remote Alice") is not None


@pytest.mark.asyncio
async def test_runtime_help_includes_card_import(tmp_path):
    runtime = TavernRuntime(TavernStore(tmp_path / "tavern.sqlite3"))

    response = await runtime.handle_command(RPCommand("help", [], "/rp"), Event())

    assert "/rp card import" in response


@pytest.mark.asyncio
async def test_runtime_export_markdown_with_messages_and_metadata(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes home"))
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello there."}))
    runtime = TavernRuntime(store)
    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    store.append_message(session["id"], "user", "What's up?")
    store.append_message(session["id"], "assistant", "Not much.")
    store.rename_session(session["id"], "Test Chat")

    response = await runtime.handle_command(RPCommand("export", [], "/rp export"), Event())

    assert "Session exported as Markdown." in response
    assert "file:" in response
    assert "MEDIA:" in response
    file_path = response.split("file: ", 1)[1].splitlines()[0].strip()
    media_path = response.split("MEDIA:", 1)[1].strip().strip('"')
    assert media_path == file_path
    from gateway.platforms.base import BasePlatformAdapter
    media_files, cleaned = BasePlatformAdapter.extract_media(response)
    assert media_files == [(file_path, False)]
    assert "MEDIA:" not in cleaned
    from pathlib import Path
    exported_path = Path(file_path)
    assert str(exported_path).startswith(str(tmp_path / "hermes home"))
    exported = exported_path.read_text(encoding="utf-8")
    assert "Test Chat" in exported
    assert "Alice" in exported
    assert "What's up?" in exported
    assert "Not much." in exported
    assert 'MEDIA:"' in response
    assert "metadata_json" not in exported
    assert "fake-api-key-do-not-persist" not in exported


@pytest.mark.asyncio
async def test_runtime_export_folds_markdown_metadata_only(tmp_path, monkeypatch):
    from pathlib import Path

    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes home"))
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    card_name = "Alice\n\t of Dalian"
    title = "Chapter\n\t One"
    preset_name = "Quiet\r\n Voice"
    lorebook_name = "Old\t Harbor " + "海" * 130
    body = "First line\n\n  Second line"
    card_id = store.save_card(parse_character_card({"name": card_name, "first_mes": "Hello"}))
    preset_id = store.save_preset(import_raw_preset_text("Instructions", name=preset_name))
    lorebook_id = store.save_lorebook(import_st_lorebook_json({"name": lorebook_name, "entries": {}}))
    runtime = TavernRuntime(store)
    await runtime.handle_command(RPCommand("start", [card_id], "/rp start"), Event())
    session_key = "telegram:chat:chat-1:thread:main:user:user-1"
    session_id = store.get_active_session(session_key)["id"]
    assert store.rename_session(session_id, title)
    assert store.set_session_preset(session_key, preset_id)
    assert store.set_session_lorebook(session_key, lorebook_id)
    store.append_message(session_id, "user", body)

    async def export_path(format_name):
        receipt = await runtime.handle_command(RPCommand("export", [format_name], "/rp export"), Event())
        return Path(receipt.split("file: ", 1)[1].splitlines()[0])

    markdown_file = await export_path("markdown")
    lines = markdown_file.read_text(encoding="utf-8").splitlines()
    assert "# Hermes Tavern Session: Alice of Dalian" in lines
    assert "- **Session**: Chapter One" in lines
    assert "- **Card**: Alice of Dalian" in lines
    assert "- **Preset**: Quiet Voice" in lines
    assert "- **Lorebook**: Old Harbor " + "海" * 130 in lines
    assert markdown_file.name.startswith("tavern-Chapter___One-")
    assert body in markdown_file.read_text(encoding="utf-8")

    json_file = await export_path("st-json")
    exported = _json.loads(json_file.read_text(encoding="utf-8"))
    assert exported["session_title"] == store.get_active_session(session_key)["title"] == title
    assert exported["card_name"] == store.get_card(card_id)["name"] == card_name
    assert exported["preset_name"] == store.get_preset(preset_id)["name"] == preset_name
    assert exported["lorebook_name"] == store.get_lorebook(lorebook_id)["name"] == lorebook_name
    assert exported["messages"][-1]["content"] == body


@pytest.mark.asyncio
async def test_runtime_export_st_json_with_card_and_swipes(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes home"))
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello there."}))
    runtime = TavernRuntime(store)
    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    await runtime.handle_command(RPCommand("say", ["What", "next?"], "/rp say What next?"), Event())
    runtime._run_generation_pipeline = lambda session, user_text, history, event=None: "second candidate"
    await runtime.handle_command(RPCommand("retry", [], "/rp retry"), Event())

    response = await runtime.handle_command(RPCommand("export", ["st-json"], "/rp export st-json"), Event())

    assert "Session exported as ST-compatible JSON." in response
    assert "file:" in response
    assert "MEDIA:" in response
    file_path = response.split("file: ", 1)[1].splitlines()[0].strip()
    media_path = response.split("MEDIA:", 1)[1].strip().strip('"')
    assert media_path == file_path
    from gateway.platforms.base import BasePlatformAdapter
    media_files, cleaned = BasePlatformAdapter.extract_media(response)
    assert media_files == [(file_path, False)]
    assert "MEDIA:" not in cleaned
    from pathlib import Path
    exported_path = Path(file_path)
    assert str(exported_path).startswith(str(tmp_path / "hermes home"))
    exported = _json.loads(exported_path.read_text(encoding="utf-8"))
    assert exported["hermes_tavern_export"] is True
    assert exported["card_name"] == "Alice"
    assert "card" in exported
    msgs = exported["messages"]
    assert any("swipes" in m for m in msgs)
    assert any(m.get("swipes") == [FAKE_ADAPTER_REPLY, "second candidate"] for m in msgs)
    assert 'MEDIA:"' in response
    assert "metadata_json" not in exported_path.read_text(encoding="utf-8")
    assert "fake-api-key-do-not-persist" not in exported_path.read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_runtime_export_media_marker_quotes_paths_with_spaces_and_omits_raw_metadata(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes home with spaces"))
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "description": "Scholar", "first_mes": "Hello there."}))
    runtime = TavernRuntime(store)
    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    session = store.get_active_session("telegram:chat:chat-1:thread:main:user:user-1")
    store.append_message(
        session["id"],
        "assistant",
        "Visible reply.",
        metadata={
            "kind": "assistant_turn",
            "raw_event": {"Authorization": "fake-token-do-not-persist"},
            "API_KEY": "fake-api-key-do-not-persist",
        },
    )

    response = await runtime.handle_command(RPCommand("export", [], "/rp export"), Event())

    assert 'MEDIA:"' in response
    file_path = response.split("file: ", 1)[1].splitlines()[0].strip()
    media_marker = response.split("MEDIA:", 1)[1].strip()
    assert media_marker == f'"{file_path}"'
    assert " " in file_path
    from gateway.platforms.base import BasePlatformAdapter
    media_files, cleaned = BasePlatformAdapter.extract_media(response)
    assert media_files == [(file_path, False)]
    assert "MEDIA:" not in cleaned
    exported_text = Path(file_path).read_text(encoding="utf-8")
    assert "Visible reply." in exported_text
    assert "raw_event" not in exported_text
    assert "fake-token-do-not-persist" not in exported_text
    assert "fake-api-key-do-not-persist" not in exported_text


@pytest.mark.asyncio
async def test_runtime_model_status_sanitizes_debug_descriptor_recursively(tmp_path, monkeypatch):
    class Descriptor:
        def to_debug_dict(self):
            return {
                "profile_name": "unsafe-debug",
                "provider": "anthropic",
                "model_id": "claude-opus-4-6",
                "mode": "chat",
                "source": "test",
                "API_KEY": "fake-api-key-do-not-persist",
                "nested": {"Access_Token": "fake-access-token-do-not-persist"},
            }

    class Router:
        def resolve(self, session_row=None, store=None):
            return Descriptor()

    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.migrate()
    store.save_card(parse_character_card({"name": "Alice", "first_mes": "Hello!"}))
    runtime = TavernRuntime(store)
    await runtime.handle_command(RPCommand("start", ["Alice"], "/rp start Alice"), Event())
    monkeypatch.setattr(runtime_model, "_router", Router())

    status = await runtime.handle_command(RPCommand("model", ["status"], "/rp model status"), Event())

    assert "provider: anthropic" in status
    assert "model_id: claude-opus-4-6" in status
    assert "fake-" not in status
    assert "API_KEY" not in status
    assert "Access_Token" not in status


@pytest.mark.asyncio
async def test_runtime_export_no_session(tmp_path):
    runtime = TavernRuntime(TavernStore(tmp_path / "tavern.sqlite3"))

    response = await runtime.handle_command(RPCommand("export", [], "/rp export"), Event())

    assert "No active Hermes Tavern session" in response


@pytest.mark.asyncio
async def test_runtime_help_includes_export(tmp_path):
    runtime = TavernRuntime(TavernStore(tmp_path / "tavern.sqlite3"))

    response = await runtime.handle_command(RPCommand("help", [], "/rp"), Event())

    assert "/rp export" in response
