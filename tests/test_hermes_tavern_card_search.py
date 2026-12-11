"""Tests for Hermes Tavern card search."""

from __future__ import annotations

import json

import pytest

from plugins.hermes_tavern.commands import RPCommand, parse_rp_command
from plugins.hermes_tavern.db import TavernStore
from plugins.hermes_tavern.importers.cards import parse_character_card
from plugins.hermes_tavern.runtime import TavernRuntime


class Source:
    platform = "telegram"
    chat_id = "chat-1"
    thread_id = None
    user_id = "user-1"


class Event:
    source = Source()
    text = ""


def test_card_search_matches_name_tags_and_description(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.save_card(parse_character_card({
        "name": "Lyra",
        "description": "A bard from Aldenmere.",
        "tags": ["fantasy", "music"],
    }))
    store.save_card(parse_character_card({
        "name": "Mira",
        "description": "A city detective.",
        "tags": ["noir"],
    }))
    runtime = TavernRuntime(store)

    by_tag = runtime.handle_command_sync(
        RPCommand("card", ["search", "fantasy"], "/rp card search fantasy"),
        Event(),
    )
    by_desc = runtime.handle_command_sync(
        RPCommand("card", ["search", "city", "detective"], "/rp card search city detective"),
        Event(),
    )
    missing = runtime.handle_command_sync(
        RPCommand("card", ["search", "space"], "/rp card search space"),
        Event(),
    )

    assert "Lyra" in by_tag
    assert "Mira" not in by_tag
    assert "start: /rp start" in by_tag
    assert "Mira" in by_desc
    assert "No Hermes Tavern character cards matched: space" in missing


def test_card_search_requires_query(tmp_path):
    runtime = TavernRuntime(TavernStore(tmp_path / "tavern.sqlite3"))

    response = runtime.handle_command_sync(
        RPCommand("card", ["search"], "/rp card search"),
        Event(),
    )

    assert response == "Usage: /rp card search <query>"


def test_card_search_skips_malformed_metadata_and_matches_healthy_description(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.save_card(parse_character_card({
        "name": "Healthy Card",
        "description": "Carries the verdant signal.",
    }))
    corrupt_id = store.save_card(parse_character_card({
        "name": "Corrupt Card",
        "description": "This metadata must not be searchable.",
    }))
    with store.connect() as conn:
        conn.execute(
            "UPDATE cards SET data_json = ? WHERE id = ?",
            ("{", corrupt_id),
        )
    runtime = TavernRuntime(store)

    response = runtime.handle_command_sync(
        RPCommand("card", ["search", "verdant", "signal"], "/rp card search verdant signal"),
        Event(),
    )

    assert "Healthy Card" in response
    assert "Corrupt Card" not in response


@pytest.mark.parametrize("data_json", ["null", "[]", '"metadata"', "42"])
def test_card_search_treats_non_object_metadata_as_empty(tmp_path, data_json):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    card_id = store.save_card(parse_character_card({
        "name": "Payload Hero",
        "tags": ["should-disappear"],
    }))
    with store.connect() as conn:
        conn.execute(
            "UPDATE cards SET data_json = ? WHERE id = ?",
            (data_json, card_id),
        )
    runtime = TavernRuntime(store)

    response = runtime.handle_command_sync(
        RPCommand("card", ["search", "Payload", "Hero"], "/rp card search Payload Hero"),
        Event(),
    )

    assert "Payload Hero — no tags" in response
    assert "should-disappear" not in response


def test_card_search_folds_multiline_tags_for_display(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    store.save_card(parse_character_card({
        "name": "Alice",
        "description": "A lighthouse keeper",
        "tags": ["slow\r\nburn", "quiet\tlibrary"],
    }))
    runtime = TavernRuntime(store)

    response = runtime.handle_command_sync(
        RPCommand("card", ["search", "lighthouse"], "/rp card search lighthouse"),
        Event(),
    )

    folded = [
        line for line in response.splitlines()
        if " — slow burn, quiet library" in line
    ]
    assert len(folded) == 1
    assert "slow\r\nburn" not in response
    assert "quiet\tlibrary" not in response

    data_json = store.get_card("Alice")["data_json"]
    stored_tags = json.loads(data_json)["tags"]
    assert "slow\r\nburn" in stored_tags
    assert "quiet\tlibrary" in stored_tags


def test_card_search_folds_multiline_names_without_rewriting_storage(tmp_path):
    """Search rows fold a card name and keep command hints usable."""
    store = TavernStore(tmp_path / "tavern.sqlite3")
    stored_name = "River\nPilot\tOne"
    card_id = store.save_card(
        parse_character_card({
            "name": stored_name,
            "description": "A river pilot",
            "tags": ["pilot"],
        })
    )
    plain_id = store.save_card(
        parse_character_card({
            "name": "River Pilot One",
            "description": "A river pilot",
            "tags": ["other"],
        })
    )
    runtime = TavernRuntime(store)

    response = runtime.handle_command_sync(
        RPCommand("card", ["search", "river", "pilot"], "/rp card search river pilot"),
        Event(),
    )

    assert f"  [{card_id[:8]}] River Pilot One — pilot" in response.splitlines()
    start_hint = f"/rp start {card_id}"
    inspect_hint = f"/rp card inspect {card_id}"
    assert f"    start: {start_hint}" in response.splitlines()
    assert f"    inspect: {inspect_hint}" in response.splitlines()
    assert f"    start: /rp start {plain_id[:8]}" in response.splitlines()
    assert f"    inspect: /rp card inspect {plain_id[:8]}" in response.splitlines()
    assert "River\nPilot" not in response

    start = parse_rp_command(start_hint)
    inspect = parse_rp_command(inspect_hint)
    assert start is not None
    assert inspect is not None
    assert runtime.handle_command_sync(start, Event()).startswith(
        f"Started Hermes Tavern session with {stored_name}."
    )
    assert runtime.handle_command_sync(inspect, Event()).splitlines()[0] == (
        f"Card: River Pilot One ({card_id[:8]})"
    )
    assert store.get_card(card_id)["name"] == stored_name
