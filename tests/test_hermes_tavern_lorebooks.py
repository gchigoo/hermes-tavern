import json
import sys
from dataclasses import asdict
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from plugins.hermes_tavern.commands import RPCommand
from plugins.hermes_tavern.db import TavernStore
from plugins.hermes_tavern.importers import MAX_LOCAL_IMPORT_BYTES
from plugins.hermes_tavern.importers.lorebooks import (
    import_embedded_lorebook_from_card,
    import_st_lorebook_json,
    import_lorebook_file,
)
from plugins.hermes_tavern.importers.cards import parse_character_card
from plugins.hermes_tavern import runtime_lore
from plugins.hermes_tavern.lorebook import (
    effective_lore_probability,
    match_lorebook_entries,
    modules_from_lore_matches,
)


def _v3_card_with_character_book(entries: dict | None = None) -> dict:
    """Minimal v3 card raw dict with an embedded character_book."""
    return {
        "spec": "chara_card_v3",
        "spec_version": "3.0",
        "data": {
            "name": "苏韵柔",
            "description": "",
            "first_mes": "",
            "character_book": {
                "name": "隐欲 V3",
                "entries": entries or {
                    "0": {"comment": "E1", "content": "First lore.", "keys": ["key1"]},
                    "1": {"comment": "E2", "content": "Second lore.", "keys": ["key2"]},
                },
            },
        },
        "name": "",
        "description": "",
        "first_mes": "",
    }


def test_embedded_lorebook_extracts_v3_character_book():
    card = parse_character_card(_v3_card_with_character_book())

    result = import_embedded_lorebook_from_card(card)

    assert result is not None
    assert result.name == "隐欲 V3"
    assert len(result.entries) == 2
    assert result.entries[0].content == "First lore."


def test_embedded_lorebook_extracts_legacy_top_level_character_book():
    raw = {
        "name": "Gareth",
        "character_book": {
            "name": "Legacy Book",
            "entries": [{"comment": "Old", "content": "Old lore.", "keys": ["old"]}],
        },
    }
    card = parse_character_card(raw)

    result = import_embedded_lorebook_from_card(card)

    assert result is not None
    assert result.name == "Legacy Book"
    assert len(result.entries) == 1


def test_embedded_lorebook_extracts_world_info_shape():
    raw = {
        "spec": "chara_card_v3",
        "data": {
            "name": "Elena",
            "world_info": {
                "name": "World Book",
                "entries": [{"comment": "W", "content": "World lore.", "keys": ["world"]}],
            },
        },
        "name": "",
    }
    card = parse_character_card(raw)

    result = import_embedded_lorebook_from_card(card)

    assert result is not None
    assert result.name == "World Book"


def test_embedded_lorebook_returns_none_when_no_book():
    card = parse_character_card({"name": "Plain Card"})

    assert import_embedded_lorebook_from_card(card) is None


@pytest.mark.parametrize(
    "primary_entry",
    (
        {"content": "   "},
        {"content": 12},
        {},
    ),
)
def test_embedded_lorebook_unusable_character_book_falls_back_to_world_info(primary_entry):
    """Unusable data.character_book entries yield the data.world_info book."""
    fallback = "Fallback world lore."
    raw = {
        "spec": "chara_card_v3",
        "data": {
            "name": "Elena",
            "character_book": {
                "name": "Broken Book",
                "entries": [primary_entry],
            },
            "world_info": {
                "name": "World Book",
                "entries": [{"comment": "W", "content": fallback, "keys": ["world"]}],
            },
        },
        "name": "",
    }
    card = parse_character_card(raw)

    result = import_embedded_lorebook_from_card(card)
    repeated = import_embedded_lorebook_from_card(card)

    assert result is not None
    assert repeated is not None
    assert result.source == f"embedded:{card.id}:data.world_info"
    assert [entry.content for entry in result.entries] == [fallback]
    assert result.id == repeated.id
    assert result.id


@pytest.mark.parametrize(
    "content",
    (
        pytest.param(None, id="absent"),
        pytest.param("   ", id="whitespace"),
        pytest.param(12, id="numeric"),
    ),
)
def test_embedded_lorebook_character_book_text_alias_wins_over_world_info(content):
    """Valid data.character_book text wins over data.world_info even if content is blank or numeric."""
    primary = "Primary text lore."
    primary_entry = {"comment": "P", "text": primary, "keys": ["primary"]}
    if content is not None:
        primary_entry["content"] = content
    raw = {
        "spec": "chara_card_v3",
        "data": {
            "name": "Elena",
            "character_book": {
                "name": "Primary Book",
                "entries": [primary_entry],
            },
            "world_info": {
                "name": "World Book",
                "entries": [{"comment": "W", "content": "Fallback world lore.", "keys": ["world"]}],
            },
        },
        "name": "",
    }
    card = parse_character_card(raw)

    result = import_embedded_lorebook_from_card(card)

    assert result is not None
    assert result.source == f"embedded:{card.id}:data.character_book"
    assert [entry.content for entry in result.entries] == [primary]


def test_embedded_lorebook_returns_none_when_all_candidate_entries_unusable():
    """Populated nested and top-level books with no usable entry import as None."""
    raw = {
        "spec": "chara_card_v3",
        "data": {
            "name": "Elena",
            "character_book": {"entries": [{"content": "   "}]},
            "world_info": {"entries": [{"content": 12}]},
        },
        "name": "",
        "character_book": {"entries": [{}]},
        "world_info": {"entries": [{"content": "\n\t"}]},
    }
    card = parse_character_card(raw)

    assert import_embedded_lorebook_from_card(card) is None


def test_embedded_lorebook_stable_id_on_repeated_calls():
    card = parse_character_card(_v3_card_with_character_book())

    result1 = import_embedded_lorebook_from_card(card)
    result2 = import_embedded_lorebook_from_card(card)

    assert result1 is not None
    assert result1.id == result2.id
    assert result1.id  # non-empty


def test_embedded_lorebook_id_differs_between_cards():
    card_a = parse_character_card(_v3_card_with_character_book())
    raw_b = _v3_card_with_character_book()
    raw_b["data"]["name"] = "顾时薇"
    card_b = parse_character_card(raw_b)

    id_a = import_embedded_lorebook_from_card(card_a).id
    id_b = import_embedded_lorebook_from_card(card_b).id

    assert id_a != id_b


def test_embedded_lorebook_store_round_trip_is_idempotent(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    card = parse_character_card(_v3_card_with_character_book())
    embedded = import_embedded_lorebook_from_card(card)

    lore_id1 = store.save_lorebook(embedded)
    lore_id2 = store.save_lorebook(embedded)

    assert lore_id1 == lore_id2
    lorebooks = store.list_lorebooks()
    assert len(lorebooks) == 1


_CONTENT_ALIASES = ("content", "entry", "text", "value")
_UNUSABLE_CONTENT_VALUES = (
    pytest.param("   ", id="whitespace"),
    pytest.param(12, id="nonzero-number"),
    pytest.param(True, id="true"),
    pytest.param(False, id="false"),
    pytest.param(["blocked"], id="nonempty-list"),
    pytest.param({"blocked": "lore"}, id="nonempty-dict"),
    pytest.param("", id="empty"),
    pytest.param(None, id="null"),
    pytest.param(0, id="zero"),
)


@pytest.mark.parametrize("selected_alias", ("entry", "text", "value"))
@pytest.mark.parametrize("unusable", _UNUSABLE_CONTENT_VALUES)
def test_lorebook_import_content_alias_skips_unusable_earlier_values(selected_alias, unusable):
    """Earlier unusable aliases fall through to the first later string with nonempty strip."""
    selected_index = _CONTENT_ALIASES.index(selected_alias)
    raw = {alias: unusable for alias in _CONTENT_ALIASES[:selected_index]}
    for alias in _CONTENT_ALIASES[selected_index:]:
        raw[alias] = f"{alias} lore"
    selected = raw[selected_alias]
    companion = "Companion lore."
    book = import_st_lorebook_json({
        "entries": [
            raw,
            {"comment": "Healthy", "content": companion},
        ],
    })

    assert [entry.content for entry in book.entries] == [selected, companion]


@pytest.mark.parametrize("winner", ("content", "entry", "text"))
def test_lorebook_import_content_alias_precedence_preserves_whitespace(winner):
    """When several aliases are usable, the earliest wins with its whitespace intact."""
    start = _CONTENT_ALIASES.index(winner)
    raw = {alias: f"  {alias} lore  " for alias in _CONTENT_ALIASES[start:]}
    book = import_st_lorebook_json({"entries": [raw]})

    assert [entry.content for entry in book.entries] == [raw[winner]]


@pytest.mark.parametrize("unusable", _UNUSABLE_CONTENT_VALUES)
def test_lorebook_import_excludes_entry_when_content_aliases_unusable(unusable):
    """An entry with only unusable content aliases is dropped; a companion remains."""
    companion = "Companion lore."
    book = import_st_lorebook_json({
        "entries": [
            {alias: unusable for alias in _CONTENT_ALIASES},
            {"comment": "Healthy", "content": companion},
        ],
    })

    assert [entry.content for entry in book.entries] == [companion]


@pytest.mark.parametrize(
    ("aliases", "expected"),
    (
        pytest.param(
            {"comment": " \t", "title": "  Atlas  ", "name": "Name"},
            "  Atlas  ",
            id="padded-title",
        ),
        pytest.param({"comment": ["bad"], "title": 12, "name": "Name"}, "Name", id="name"),
        pytest.param({"comment": " \n", "title": {}, "name": None}, "0", id="zero-uid"),
        pytest.param(
            {"comment": "  Comment  ", "title": "Title", "name": "Name"},
            "  Comment  ",
            id="comment-first",
        ),
    ),
)
def test_lorebook_import_title_aliases(aliases, expected):
    raw = {"uid": 0, "id": "later", "content": "Lore.", **aliases}
    entry, = import_st_lorebook_json({"entries": [raw]}).entries

    assert entry.title == expected
    assert entry.id == "0"
    assert entry.raw == raw


@pytest.mark.parametrize(
    ("aliases", "expected"),
    (
        pytest.param(
            {"name": " \t", "world_info_name": "  Legacy Atlas  "},
            "  Legacy Atlas  ",
            id="blank-primary-uses-padded-legacy",
        ),
        pytest.param(
            {"name": ["Malformed"], "world_info_name": 12},
            "Default Atlas",
            id="malformed-aliases-use-default",
        ),
        pytest.param(
            {"name": "  Primary Atlas  ", "world_info_name": "Legacy Atlas"},
            "  Primary Atlas  ",
            id="padded-primary-wins",
        ),
    ),
)
def test_lorebook_import_name_aliases(aliases, expected):
    raw = {"entries": [{"content": "The library opens at dawn."}], **aliases}
    lorebook = import_st_lorebook_json(raw, default_name="Default Atlas")

    assert lorebook.name == expected
    assert lorebook.raw == raw


@pytest.mark.parametrize(
    ("raw", "expected"),
    (
        pytest.param(
            {
                "entries": "invalid",
                "world_info": [{"content": "World lore."}],
                "items": [{"content": "Item lore."}],
            },
            [("entry_0", "World lore.")],
            id="invalid-primary-container",
        ),
        pytest.param(
            {
                "entries": [None, "invalid"],
                "world_info": {
                    "z": {"content": "First lore."},
                    "ignored": 12,
                    "a": {"uid": "explicit", "text": "  Second lore.  "},
                },
            },
            [("z", "First lore."), ("explicit", "  Second lore.  ")],
            id="primary-list-without-records",
        ),
        pytest.param(
            {
                "entries": {"ignored": "invalid"},
                "world_info": [None],
                "items": [{"content": "Item lore."}],
            },
            [("entry_0", "Item lore.")],
            id="final-alias",
        ),
        pytest.param(
            {
                "entries": [None, {"content": "Primary lore."}],
                "world_info": [{"content": "World lore."}],
                "items": [{"content": "Item lore."}],
            },
            [("entry_0", "Primary lore.")],
            id="valid-primary-wins",
        ),
        pytest.param(
            {
                "entries": [{"content": "   "}],
                "world_info": [{"content": "World lore."}],
            },
            [],
            id="record-with-unusable-content-keeps-primary",
        ),
    ),
)
def test_lorebook_import_selects_first_alias_with_dict_records(raw, expected):
    book = import_st_lorebook_json(raw)

    assert [(entry.id, entry.content) for entry in book.entries] == expected


def test_lorebook_imports_st_entries_dict_shape():
    lorebook = import_st_lorebook_json({
        "name": "Atlas",
        "entries": {
            "1": {"comment": "Moon", "content": "The moon is cracked.", "keys": ["moon"], "order": 2},
            "2": {"comment": "Sun", "content": "The sun is blue.", "key": "sun", "disable": True},
        },
    })

    assert lorebook.name == "Atlas"
    assert len(lorebook.entries) == 2
    assert lorebook.entries[0].title == "Moon"
    assert lorebook.entries[0].keys == ("moon",)
    assert lorebook.entries[1].enabled is False


@pytest.mark.parametrize(
    ("raw_keys", "keys", "secondary_keys"),
    (
        pytest.param(
            {
                "keys": [None, " moon\t", {}, 42, "", "\u3000", ["nested"], "crater  "],
                "key": "ignored primary alias",
                "keysecondary": ["", " dusk ", False, None, "\t", {"text": "ignore"}, 7, "night"],
                "filters": ["ignored secondary alias"],
            },
            (" moon\t", "crater  "),
            (" dusk ", "night"),
            id="mixed-lists",
        ),
        pytest.param(
            {"keys": [], "key": " moon ", "filters": " dawn\t"},
            (" moon ",),
            (" dawn\t",),
            id="scalar-aliases",
        ),
        pytest.param(
            {"primary_keys": 8, "secondary_keys": {"text": "ignore"}},
            (),
            (),
            id="invalid-scalars",
        ),
        pytest.param(
            {
                "keys": "\u3000\t",
                "key": " moon ",
                "primary_keys": ["ignored primary alias"],
                "secondary_keys": [None, "\n"],
                "keysecondary": [" dusk "],
                "filters": "ignored secondary alias",
            },
            (" moon ",),
            (" dusk ",),
            id="unusable-first-aliases",
        ),
        pytest.param(
            {
                "keys": {"text": "ignore"},
                "key": [None, "\t"],
                "primary_keys": [" crater "],
                "secondary_keys": ["night"],
                "keysecondary": "ignored second alias",
                "filters": "ignored third alias",
            },
            (" crater ",),
            ("night",),
            id="third-primary-and-first-secondary",
        ),
        pytest.param(
            {
                "keys": ["moon"],
                "secondary_keys": True,
                "keysecondary": " \u3000",
                "filters": " dawn\t",
            },
            ("moon",),
            (" dawn\t",),
            id="first-primary-and-third-secondary",
        ),
    ),
)
def test_lorebook_import_filters_invalid_keywords(raw_keys, keys, secondary_keys):
    lorebook = import_st_lorebook_json({"entries": [{"content": "Lore.", **raw_keys}]})

    assert lorebook.entries[0].keys == keys
    assert lorebook.entries[0].secondary_keys == secondary_keys


@pytest.mark.parametrize(
    ("flags", "expected"),
    (
        pytest.param({}, True, id="native-absence-defaults-enabled"),
        pytest.param({"enabled": 0}, False, id="explicit-numeric-zero"),
        pytest.param({"enabled": 1}, True, id="explicit-numeric-one"),
        pytest.param({"enabled": "false"}, False, id="explicit-text-false"),
        pytest.param({"enabled": "true"}, True, id="explicit-text-true"),
        pytest.param({"enabled": "false", "disabled": "true"}, False, id="explicit-disabled-wins"),
        pytest.param({"enabled": "true", "disable": True}, True, id="explicit-enabled-wins"),
        pytest.param({"disable": "false"}, True, id="disable-text-false"),
        pytest.param({"disabled": "0"}, True, id="disabled-text-zero"),
        pytest.param({"disable": "true"}, False, id="disable-text-true"),
        pytest.param({"disabled": 1}, False, id="disabled-numeric-one"),
        pytest.param({"enabled": "unknown", "disable": "false"}, True, id="unknown-enabled-uses-default"),
        pytest.param({"disabled": "unknown"}, False, id="unknown-negative-is-conservative"),
    ),
)
def test_lorebook_import_normalizes_legacy_enabled_flags(flags, expected):
    """Public lorebook import normalizes enabled and negative legacy aliases."""
    lorebook = import_st_lorebook_json({"entries": [{"content": "Lore.", **flags}]})

    assert lorebook.entries[0].enabled is expected


@pytest.mark.parametrize(
    ("flags", "expected_constant", "expected_regex"),
    (
        pytest.param(
            {"constant": "false", "regex": "0"},
            False,
            False,
            id="recognized-false-strings",
        ),
        pytest.param(
            {"always_active": "true", "use_regex": "yes"},
            True,
            True,
            id="recognized-true-alias-strings",
        ),
        pytest.param(
            {
                "constant": "false",
                "always_active": "true",
                "regex": "off",
                "use_regex": "on",
            },
            True,
            True,
            id="aliases-remain-or-combined",
        ),
        pytest.param(
            {"constant": "unknown", "regex": "unknown"},
            True,
            True,
            id="unrecognized-strings-retain-truthiness-fallback",
        ),
        pytest.param(
            {
                "constant": True,
                "always_active": False,
                "regex": True,
                "use_regex": False,
            },
            True,
            True,
            id="native-booleans-preserved",
        ),
        pytest.param(
            {
                "constant": False,
                "always_active": False,
                "regex": False,
                "use_regex": False,
            },
            False,
            False,
            id="native-false-booleans-preserved",
        ),
    ),
)
def test_lorebook_import_normalizes_legacy_constant_and_regex_flags(
    flags,
    expected_constant,
    expected_regex,
):
    """Public lorebook import normalizes serialized constant and regex aliases."""
    lorebook = import_st_lorebook_json({"entries": [{"content": "Lore.", **flags}]})

    entry = lorebook.entries[0]
    assert entry.constant is expected_constant
    assert entry.regex is expected_regex


def test_lorebook_entry_id_keeps_integer_zero():
    """Integer 0 wins by uid/id/key precedence; False and other falsy values fall back."""
    uid_zero = import_st_lorebook_json({
        "name": "Ids",
        "entries": [
            {"uid": 0, "id": "later", "content": "Uid zero.", "keys": ["uid"]},
        ],
    })
    id_zero = import_st_lorebook_json({
        "name": "Ids",
        "entries": [
            {"id": 0, "key": "later", "content": "Id zero."},
        ],
    })
    key_zero = import_st_lorebook_json({
        "name": "Ids",
        "entries": [
            {"uid": False, "id": "", "key": 0, "content": "Key zero."},
        ],
    })
    fallback = import_st_lorebook_json({
        "name": "Ids",
        "entries": [
            {"content": "Missing id."},
            {"uid": False, "id": False, "key": False, "content": "False id."},
            {"uid": "", "id": None, "key": 0.0, "content": "Other falsy."},
        ],
    })

    assert uid_zero.entries[0].id == "0"
    assert id_zero.entries[0].id == "0"
    assert id_zero.entries[0].keys == ("later",)
    assert key_zero.entries[0].id == "0"
    assert [entry.id for entry in fallback.entries] == ["entry_0", "entry_1", "entry_2"]


@pytest.mark.parametrize(
    ("ids", "expected_id"),
    [
        pytest.param({"uid": " \t", "id": "later"}, "later", id="later-id"),
        pytest.param({"uid": " ", "id": "\t", "key": "\n"}, "entry_0", id="generated-id"),
        pytest.param({"uid": " padded ", "id": "later"}, " padded ", id="padded-id"),
    ],
)
def test_lorebook_entry_id_skips_blank_strings(ids, expected_id):
    lorebook = import_st_lorebook_json({"entries": [{"content": "Lore.", **ids}]})

    assert lorebook.entries[0].id == expected_id


@pytest.mark.parametrize(
    ("fallback_ids", "explicit_id", "expected_id"),
    [
        pytest.param({"uid": " ", "id": "moon"}, "moon", "entry_0", id="alias"),
        pytest.param({"uid": " "}, "entry_0", "entry_0_1", id="generated"),
    ],
)
def test_lorebook_entry_id_blank_fallback_collision_in_store(
    tmp_path, fallback_ids, explicit_id, expected_id,
):
    lorebook = import_st_lorebook_json({"entries": [
        {**fallback_ids, "content": "Fallback lore."},
        {"uid": explicit_id, "content": "Explicit lore."},
    ]})
    store = TavernStore(tmp_path / "tavern.sqlite3")
    lorebook_id = store.save_lorebook(lorebook)

    assert [
        (entry["id"], entry["title"], entry["content"])
        for entry in store.list_lorebook_entries(lorebook_id)
    ] == [
        (f"{lorebook_id}:{expected_id}", expected_id, "Fallback lore."),
        (f"{lorebook_id}:{explicit_id}", explicit_id, "Explicit lore."),
    ]


def test_lorebook_entry_id_blank_fallback_reserves_later_preferred_ids():
    data = {"entries": [
        {"uid": "\t", "id": "moon", "comment": "moon", "content": "Fallback lore."},
        {"uid": "moon", "content": "Explicit moon lore."},
        {"uid": "entry_0", "content": "Explicit base."},
        {"uid": "entry_0_1", "content": "Explicit suffix."},
        {"uid": "\u2003", "key": "entry_0_2", "content": "Preferred suffix."},
    ]}
    expected = [
        ("entry_0_3", "moon"),
        ("moon", "moon"),
        ("entry_0", "entry_0"),
        ("entry_0_1", "entry_0_1"),
        ("entry_0_2", "entry_0_2"),
    ]

    for _ in range(2):
        lorebook = import_st_lorebook_json(data)
        assert [(entry.id, entry.title) for entry in lorebook.entries] == expected


def test_lorebook_entry_id_keeps_legacy_duplicate_canonical_ids():
    lorebook = import_st_lorebook_json({"entries": [
        {"uid": 0, "content": "Numeric zero."},
        {"uid": False, "id": " ", "key": 0, "content": "Blank id fallback."},
        {"id": "0", "content": "Text zero."},
        {"uid": True, "id": " ", "content": "Boolean true."},
    ]})

    assert [entry.id for entry in lorebook.entries] == ["0", "entry_1", "0", "True"]


def test_lorebook_integer_zero_and_one_stay_distinct_in_store(tmp_path):
    """A 0/1 id pair both survive TavernStore instead of collapsing the zero id."""
    lorebook = import_st_lorebook_json({
        "name": "Pair",
        "entries": [
            {"uid": 0, "id": 9, "comment": "Zero", "content": "Zero lore", "keys": ["zero"]},
            {"uid": 1, "comment": "One", "content": "One lore", "keys": ["one"]},
        ],
    })

    assert [entry.id for entry in lorebook.entries] == ["0", "1"]

    store = TavernStore(tmp_path / "tavern.sqlite3")
    lorebook_id = store.save_lorebook(lorebook)
    stored = store.list_lorebook_entries(lorebook_id)

    assert [entry["id"] for entry in stored] == [f"{lorebook_id}:0", f"{lorebook_id}:1"]
    assert [entry["title"] for entry in stored] == ["Zero", "One"]


@pytest.mark.parametrize("field", ("insertion_order", "order", "displayIndex"))
def test_lorebook_import_zero_order_controls_budget(field):
    """Integer zero order is kept and spends the token budget before a later entry."""
    book = import_st_lorebook_json({
        "name": "Orders",
        "entries": [
            {"uid": "one", "comment": "A one", "content": "BBBB", "constant": True, "insertion_order": 1},
            {"uid": "zero", "comment": "Z zero", "content": "AAAA", "constant": True, field: 0},
        ],
    })

    assert [entry.insertion_order for entry in book.entries] == [1, 0]

    result = match_lorebook_entries([asdict(entry) for entry in book.entries], "", token_budget=1)
    modules = modules_from_lore_matches(result)

    assert [item.entry_id for item in result.matches] == ["zero"]
    assert [(item.entry_id, item.reason) for item in result.excluded] == [("one", "token budget exceeded")]
    assert [module.content for module in modules] == ["AAAA"]
    assert result.token_budget == 1


@pytest.mark.parametrize(
    ("order_fields", "expected_order"),
    (
        ({"insertion_order": 0, "order": 9}, 0),
        ({"order": 0, "displayIndex": 9}, 0),
        ({"insertion_order": -1, "order": 9}, -1),
        ({"insertion_order": 1, "order": 9}, 1),
        ({"insertion_order": "0", "order": 9}, 0),
        ({}, 1),
        ({"insertion_order": None, "order": 9}, 9),
        ({"insertion_order": "", "order": 9}, 9),
        ({"insertion_order": False, "order": 9}, 9),
        ({"insertion_order": 0.0, "order": 9}, 9),
        ({"insertion_order": "invalid", "order": 9}, 1),
        ({"displayIndex": False}, 0),
        ({"displayIndex": 0.0}, 0),
    ),
)
def test_lorebook_import_order_precedence_and_fallbacks(order_fields, expected_order):
    """Present numeric orders win; empty sentinels fall through and invalid values use the index."""
    book = import_st_lorebook_json({
        "name": "Orders",
        "entries": [
            {"uid": "filler", "content": "Filler."},
            {"uid": "target", "content": "Target.", **order_fields},
        ],
    })

    assert book.entries[1].insertion_order == expected_order


@pytest.mark.parametrize("field", ("insertion_order", "order", "displayIndex"))
def test_lorebook_file_import_infinite_order_falls_back(field, tmp_path):
    """JSON Infinity on any order alias falls back instead of aborting the import."""
    path = tmp_path / "infinite-order.json"
    path.write_text(
        f'{{"entries": [{{"content": "Filler."}}, {{"content": "Target.", "{field}": Infinity}}]}}',
        encoding="utf-8",
    )

    book = import_lorebook_file(path)

    assert book.entries[1].insertion_order == 1


@pytest.mark.parametrize(
    ("field", "other_orders", "fallback"),
    (
        ("insertion_order", {"order": 8}, 1),
        ("order", {"displayIndex": 8}, 1),
        ("displayIndex", {}, 1),
        ("priority", {"order": 8}, 0),
    ),
)
@pytest.mark.parametrize(
    ("value", "in_range"),
    (
        pytest.param(-(2**63) - 1, False, id="below-minimum"),
        pytest.param(-(2**63), True, id="minimum"),
        pytest.param(2**63 - 1, True, id="maximum"),
        pytest.param(2**63, False, id="above-maximum"),
        pytest.param(str(-(2**63)), True, id="minimum-string"),
        pytest.param(str(2**63), False, id="above-maximum-string"),
    ),
)
def test_lorebook_file_import_sqlite_integer_range(field, other_orders, fallback, value, in_range, tmp_path):
    target = {
        "uid": "target",
        "comment": "Moon",
        "content": "Moon lore.",
        "keys": ["moon"],
        "priority": 7,
        "probability": 25,
        **other_orders,
        field: value,
    }
    payload = {"name": "Atlas", "entries": [{"content": "Filler."}, target]}
    path = tmp_path / "integer-range.json"
    path.write_text(json.dumps(payload), encoding="utf-8")

    store = TavernStore(tmp_path / "tavern.sqlite3")
    lorebook_id = store.save_lorebook(import_lorebook_file(path))
    entries = store.list_lorebook_entries(lorebook_id)
    assert len(entries) == 2
    saved = next(entry for entry in entries if entry["id"] == f"{lorebook_id}:target")

    expected = int(value) if in_range else fallback
    if field == "priority":
        assert (saved["insertion_order"], saved["priority"]) == (8, expected)
    else:
        assert (saved["insertion_order"], saved["priority"]) == (expected, 7)
    assert saved["title"] == "Moon"
    assert saved["content"] == "Moon lore."
    assert json.loads(saved["keys_json"]) == ["moon"]
    assert saved["probability"] == 0.25
    assert json.loads(saved["raw_json"]) == target


@pytest.mark.parametrize("field", ("probability", "chance"))
@pytest.mark.parametrize("huge", (10**400, -(10**400)))
def test_lorebook_import_huge_probability_falls_back(field, huge):
    """Huge integer probability or chance falls back to 1.0; a percent still scales."""
    book = import_st_lorebook_json({
        "name": "Odds",
        "entries": [
            {"uid": "huge", "content": "Huge.", field: huge},
            {"uid": "healthy", "content": "Healthy.", "probability": 25},
        ],
    })

    assert [entry.probability for entry in book.entries] == [1.0, 0.25]


@pytest.mark.parametrize("field", ("probability", "chance"))
@pytest.mark.parametrize("value", ("NaN", "Infinity", "-Infinity"))
def test_lorebook_import_non_finite_probability_falls_back(field, value):
    """Non-finite probability aliases default to certain inclusion."""
    book = import_st_lorebook_json({
        "entries": [{"content": "Lore.", field: value}],
    })

    assert book.entries[0].probability == 1.0


@pytest.mark.parametrize("value", (None, True, False, 42, 1.5, "lorebook"))
def test_lorebook_file_import_rejects_scalar_json(tmp_path, value):
    path = tmp_path / "scalar.json"
    path.write_text(json.dumps(value), encoding="utf-8")

    with pytest.raises(ValueError) as error:
        import_lorebook_file(path)
    assert str(error.value) == "Lorebook JSON must contain an object or an array."


def test_lorebook_file_import_json_array(tmp_path):
    entries = [{"comment": "Moon", "content": "Moon lore.", "keys": ["moon"]}]
    path = tmp_path / "array-lorebook.json"
    path.write_text(json.dumps(entries), encoding="utf-8")

    book = import_lorebook_file(path)

    assert book.name == "array-lorebook"
    assert book.source == str(path)
    assert book.raw == {"entries": entries}
    assert [(entry.title, entry.content, entry.keys) for entry in book.entries] == [
        ("Moon", "Moon lore.", ("moon",)),
    ]


@pytest.mark.parametrize("encoding", ("utf-8", "utf-8-sig"))
def test_lorebook_file_import_unicode_json(tmp_path, encoding):
    """UTF-8 and UTF-8-SIG lorebook files keep Unicode fields and no leading BOM."""
    payload = {
        "name": "隐欲 · Élodie",
        "entries": [
            {
                "comment": "月相",
                "content": "月亮裂开了，café 仍亮着。",
                "keys": ["月亮", "Élodie"],
            },
        ],
    }
    path = tmp_path / "unicode-lorebook.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding=encoding)

    book = import_lorebook_file(path)
    entry = book.entries[0]
    imported = (
        book.name,
        book.source,
        json.dumps(book.raw, ensure_ascii=False),
        entry.id,
        entry.title,
        entry.content,
        *entry.keys,
    )

    assert book.name == "隐欲 · Élodie"
    assert book.source == str(path)
    assert book.raw == payload
    assert entry.id == "entry_0"
    assert entry.title == "月相"
    assert entry.content == "月亮裂开了，café 仍亮着。"
    assert entry.keys == ("月亮", "Élodie")
    assert all("\ufeff" not in item for item in imported)


def test_lorebook_store_round_trips_entries(tmp_path):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    lorebook = import_st_lorebook_json({"name": "Atlas", "entries": [{"comment": "Moon", "content": "Moon lore", "keys": ["moon"]}]})

    lorebook_id = store.save_lorebook(lorebook)
    stored = store.get_lorebook(lorebook_id)
    entries = store.list_lorebook_entries(lorebook_id)

    assert stored["name"] == "Atlas"
    assert entries[0]["title"] == "Moon"
    assert json.loads(entries[0]["keys_json"]) == ["moon"]


def test_lorebook_importer_rejects_oversize_json(tmp_path):
    path = tmp_path / "oversize-lorebook.json"
    path.write_text(
        json.dumps({"name": "Atlas", "entries": [{"comment": "Moon", "content": "A" * (MAX_LOCAL_IMPORT_BYTES + 1)}]}),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="too large"):
        import_lorebook_file(path)


def test_lorebook_matcher_reports_matches_and_exclusions():
    entries = [
        {"id": "1", "title": "Moon", "content": "Moon lore", "keys_json": '["moon"]', "enabled": 1, "probability": 1, "priority": 1},
        {"id": "2", "title": "Sun", "content": "Sun lore", "keys_json": '["sun"]', "enabled": 1, "probability": 0},
        {"id": "3", "title": "Always", "content": "Always lore", "keys_json": "[]", "enabled": 1, "constant": 1, "probability": 1},
    ]

    result = match_lorebook_entries(entries, "The moon rises.")
    modules = modules_from_lore_matches(result)

    assert [m.name for m in modules] == ["lore:Moon", "lore:Always"]
    assert any(ex.title == "Sun" and ex.reason == "probability=0" for ex in result.excluded)


def test_lorebook_matcher_rolls_only_for_matching_entries():
    rng = Mock()
    rng.random.side_effect = [0.2, 0.8, 0.2]
    entry = {"content": "Lore text", "keys": ["moon"], "probability": 0.5}
    entries = [
        {**entry, "id": "no-key-match", "keys": ["sun"]},
        {**entry, "id": "activated"},
        {**entry, "id": "roll-miss"},
    ]

    result = match_lorebook_entries(entries, "The moon rises.", rng=rng)

    assert [(item.entry_id, item.reason) for item in result.matches] == [
        ("activated", "key match: moon"),
    ]
    assert [(item.entry_id, item.reason) for item in result.excluded] == [
        ("no-key-match", "no primary key match"),
        ("roll-miss", "probability miss (0.5)"),
    ]
    assert rng.random.call_count == 2


def test_lorebook_matcher_skips_raw_json_without_a_secondary_filter(tmp_path, monkeypatch):
    store = TavernStore(tmp_path / "tavern.sqlite3")
    lorebook = import_st_lorebook_json({
        "name": "Atlas",
        "entries": [
            {"comment": "Moon", "content": "Moon lore", "keys": ["moon"]},
            {"comment": "Sun", "content": "Sun lore", "keys": ["sun"]},
            {
                "comment": "Star",
                "content": "Star lore",
                "keys": ["star"],
                "keysecondary": ["moon"],
            },
        ],
    })
    entries = store.list_lorebook_entries(store.save_lorebook(lorebook))
    raw_payloads = {entry["raw_json"]: entry["title"] for entry in entries}
    decoded_entries = []
    loads = json.loads

    def recording_loads(value, *args, **kwargs):
        if isinstance(value, str) and value in raw_payloads:
            decoded_entries.append(raw_payloads[value])
        return loads(value, *args, **kwargs)

    monkeypatch.setattr(json, "loads", recording_loads)
    result = match_lorebook_entries(entries, "The moon rises.")

    assert [item.title for item in result.matches] == ["Moon"]
    assert {item.title: item.reason for item in result.excluded} == {
        "Sun": "no primary key match",
        "Star": "no primary key match",
    }
    assert decoded_entries == []


@pytest.mark.parametrize(
    "nested_keys",
    [
        pytest.param(
            "[" * (sys.getrecursionlimit() + 1) + '"moon"' + "]" * (sys.getrecursionlimit() + 1),
            id="deep-json-list",
        ),
        pytest.param('["moon", ["moon"]]', id="shallow-json-list"),
        pytest.param('["moon", {"key": "moon"}]', id="shallow-json-object"),
        pytest.param(("moon", ("moon",)), id="shallow-tuple"),
    ],
)
@pytest.mark.parametrize(
    ("key_field", "raw_json", "matched"),
    [
        pytest.param("keys_json", None, False, id="primary-default"),
        pytest.param("keys_json", '{"selective": false}', False, id="primary-selective-off"),
        pytest.param("secondary_keys_json", None, False, id="secondary-default"),
        pytest.param("secondary_keys_json", '{"selective": true}', False, id="secondary-selective-on"),
        pytest.param("secondary_keys_json", '{"selective": false}', True, id="secondary-selective-off"),
    ],
)
def test_lorebook_matcher_handles_nested_keys(key_field, raw_json, matched, nested_keys):
    entry = {"id": "nested", "content": "Lore with nested keys", "keys_json": '["moon"]'}
    entry[key_field] = nested_keys
    if raw_json is not None:
        entry["raw_json"] = raw_json
    healthy = {"id": "healthy", "content": "Healthy lore", "keys_json": '["moon"]'}

    result = match_lorebook_entries([healthy, entry], "The moon rises.")

    expected_matches = [("healthy", "key match: moon")]
    expected_exclusions = []
    if matched:
        expected_matches.append(("nested", "key match: moon"))
    else:
        expected_exclusions.append(("nested", "invalid key nesting"))
    assert [(item.entry_id, item.reason) for item in result.matches] == expected_matches
    assert [(item.entry_id, item.reason) for item in result.excluded] == expected_exclusions


@pytest.mark.parametrize(
    "probability",
    (float("-inf"), 10**400, -(10**400)),
    ids=("negative-infinity", "positive-overflow", "negative-overflow"),
)
def test_lorebook_matcher_invalid_probability_defaults_to_certain_and_zero_excludes(probability):
    result = match_lorebook_entries(
        [
            {
                "id": "invalid",
                "title": "Invalid probability",
                "content": "Lore with invalid probability",
                "constant": True,
                "probability": probability,
            },
            {
                "id": "zero",
                "title": "Zero",
                "content": "Zero lore",
                "constant": True,
                "probability": 0.0,
            },
        ],
        "",
    )

    assert [item.entry_id for item in result.matches] == ["invalid"]
    assert [(item.entry_id, item.reason) for item in result.excluded] == [
        ("zero", "probability=0"),
    ]


def test_lorebook_matcher_infinite_insertion_order_defaults_to_zero():
    result = match_lorebook_entries(
        [
            {
                "id": "infinite-order",
                "title": "Infinite order",
                "content": "Infinite lore",
                "enabled": True,
                "constant": True,
                "insertion_order": float("inf"),
            },
        ],
        "",
    )

    assert [item.entry_id for item in result.matches] == ["infinite-order"]
    assert result.matches[0].module.insertion_order == 0


@pytest.mark.parametrize(
    ("enabled_fields", "expected_match"),
    (
        pytest.param({"enabled": False}, False, id="native-false"),
        pytest.param({"enabled": True}, True, id="native-true"),
        pytest.param({"enabled": 0}, False, id="native-zero"),
        pytest.param({"enabled": 1}, True, id="native-one"),
        pytest.param({}, True, id="missing-falls-back-to-enabled"),
        pytest.param({"enabled": "historical-value"}, True, id="unknown-falls-back-to-truthiness"),
        pytest.param({"enabled": None}, False, id="none-falls-back-to-truthiness"),
        pytest.param({"enabled": "false"}, False, id="string-false"),
        pytest.param({"enabled": "true"}, True, id="string-true"),
    ),
)
def test_lorebook_matcher_normalizes_legacy_enabled_values(enabled_fields, expected_match):
    result = match_lorebook_entries(
        [
            {
                "id": "enabled",
                "title": "Enabled",
                "content": "Lore",
                "constant": True,
                **enabled_fields,
            },
        ],
        "",
    )

    assert [item.entry_id for item in result.matches] == (["enabled"] if expected_match else [])
    assert [item.reason for item in result.excluded] == ([] if expected_match else ["disabled"])


@pytest.mark.parametrize(
    ("entry_fields", "text", "expected_match", "expected_reason"),
    (
        pytest.param(
            {"constant": "false", "keys_json": json.dumps(["moon"])},
            "sun",
            False,
            "no primary key match",
            id="serialized-false-constant-is-not-always-active",
        ),
        pytest.param(
            {"regex": "0", "keys_json": json.dumps(["moon."])},
            "moonX",
            False,
            "no primary key match",
            id="serialized-zero-regex-keeps-key-literal",
        ),
        pytest.param(
            {"constant": "yes"},
            "",
            True,
            "constant",
            id="recognized-constant-positive-is-always-active",
        ),
        pytest.param(
            {"regex": "on", "keys_json": json.dumps(["moon rises"])},
            "The moon rises.",
            True,
            "key match: moon rises",
            id="recognized-regex-positive-matches-ordinary-pattern",
        ),
    ),
)
def test_lorebook_matcher_normalizes_persisted_canonical_flags(
    entry_fields, text, expected_match, expected_reason
):
    result = match_lorebook_entries(
        [{
            "id": "canonical",
            "title": "Canonical",
            "content": "Lore",
            "enabled": 1,
            "probability": 1,
            **entry_fields,
        }],
        text,
    )

    if expected_match:
        assert [(item.entry_id, item.reason) for item in result.matches] == [
            ("canonical", expected_reason)
        ]
        assert not result.excluded
    else:
        assert not result.matches
        assert [(item.entry_id, item.reason) for item in result.excluded] == [
            ("canonical", expected_reason)
        ]


@pytest.mark.parametrize(
    ("entry_fields", "text", "expected_reason"),
    (
        pytest.param(
            {"always_active": "yes"},
            "",
            "constant",
            id="legacy-always-active-alias",
        ),
        pytest.param(
            {"use_regex": "on", "keys_json": json.dumps(["moon."])},
            "moonX",
            "key match: moon.",
            id="legacy-use-regex-alias",
        ),
    ),
)
def test_lorebook_matcher_honors_legacy_matching_flag_aliases(entry_fields, text, expected_reason):
    result = match_lorebook_entries(
        [{
            "id": "legacy-alias",
            "title": "Legacy alias",
            "content": "Lore",
            "enabled": 1,
            "probability": 1,
            **entry_fields,
        }],
        text,
    )

    assert [(item.entry_id, item.reason) for item in result.matches] == [
        ("legacy-alias", expected_reason)
    ]
    assert not result.excluded


def test_lorebook_bad_regex_is_excluded_not_raised():
    result = match_lorebook_entries([
        {"id": "1", "title": "Broken", "content": "Broken lore", "keys_json": '["["]', "enabled": 1, "regex": 1, "probability": 1}
    ], "text")

    assert not result.matches
    assert "regex error" in result.excluded[0].reason


def test_lorebook_regex_matches_normal_pattern():
    pattern = json.dumps(["moon\\s+.*"])

    result = match_lorebook_entries([
        {
            "id": "1",
            "title": "Moon",
            "content": "Moon lore",
            "keys_json": pattern,
            "enabled": 1,
            "regex": 1,
            "probability": 1,
        }
    ], "The moon rises over the sea.")

    assert len(result.matches) == 1
    assert result.matches[0].title == "Moon"
    assert result.matches[0].reason == "key match: moon\\s+.*"


def test_lorebook_nested_quantifier_is_rejected_before_search(monkeypatch):
    monkeypatched = {"called": False}

    def fail_search(*args, **kwargs):
        monkeypatched["called"] = True
        raise AssertionError("re.search should not be called for nested quantifiers")

    monkeypatch.setattr("plugins.hermes_tavern.lorebook.re.search", fail_search)

    result = match_lorebook_entries([
        {
            "id": "1",
            "title": "Nested",
            "content": "Nested lore",
            "keys_json": '["(a+)+"]',
            "enabled": 1,
            "regex": 1,
            "probability": 1,
        }
    ], "aaaa")

    assert len(result.matches) == 0
    assert result.excluded[0].reason == "regex rejected: nested quantifier"
    assert not monkeypatched["called"]


def test_lorebook_regex_longer_than_256_is_rejected():
    long_pattern = "a" * 257

    result = match_lorebook_entries([
        {
            "id": "1",
            "title": "Long",
            "content": "Long lore",
            "keys_json": f'[{json.dumps(long_pattern)}]',
            "enabled": 1,
            "regex": 1,
            "probability": 1,
        }
    ], "aaaa")

    assert len(result.matches) == 0
    assert result.excluded[0].reason == "regex rejected: pattern too long"


def test_lorebook_secondary_regex_rejection_excludes_entry():
    result = match_lorebook_entries([
        {
            "id": "1",
            "title": "SecondaryNested",
            "content": "Nested lore",
            "keys_json": '["moon"]',
            "secondary_keys_json": '["(a+)+"]',
            "enabled": 1,
            "regex": 1,
            "probability": 1,
        }
    ], "moon aaa")

    assert len(result.matches) == 0
    assert result.excluded[0].reason == "regex rejected: nested quantifier"


@pytest.mark.parametrize(
    ("primary_key", "secondary_key", "probe", "expected_reason"),
    [
        pytest.param("mo+n", "(a+)+", "moon", "regex rejected: nested quantifier", id="nested-quantifier"),
        pytest.param("moon", "b" * 257, "moon aaa", "regex rejected: pattern too long", id="pattern-too-long"),
    ],
)
def test_lorebook_selective_false_skips_secondary_regex_rejection(
    monkeypatch, primary_key, secondary_key, probe, expected_reason
):
    import re

    real_search = re.search

    def guarded_search(pattern, string, flags=0):
        if pattern == secondary_key:
            raise AssertionError(f"re.search should not be called for rejected secondary key {pattern!r}")
        return real_search(pattern, string, flags=flags)

    monkeypatch.setattr("plugins.hermes_tavern.lorebook.re.search", guarded_search)

    base = {
        "content": "Selective lore",
        "keys_json": json.dumps([primary_key]),
        "secondary_keys_json": json.dumps([secondary_key]),
        "enabled": 1,
        "regex": 1,
        "probability": 1,
    }
    entries = [
        {**base, "id": "off", "title": "SelectiveOff", "raw_json": '{"selective": false}'},
        {**base, "id": "on", "title": "SelectiveOn", "raw_json": '{"selective": true}'},
        {**base, "id": "default", "title": "SelectiveDefault"},
    ]

    result = match_lorebook_entries(entries, probe)
    modules = modules_from_lore_matches(result)

    assert [(item.entry_id, item.reason) for item in result.matches] == [("off", f"key match: {primary_key}")]
    assert [module.name for module in modules] == ["lore:SelectiveOff"]
    assert [(item.entry_id, item.reason) for item in result.excluded] == [
        ("on", expected_reason),
        ("default", expected_reason),
    ]


@pytest.mark.parametrize(
    ("secondary_key", "expected_reason", "exact_reason"),
    [
        pytest.param("[", "regex error: ", False, id="syntax-error"),
        pytest.param("night", "secondary key filter miss", True, id="filter-miss"),
    ],
)
def test_lorebook_selective_false_skips_executable_secondary_regex(
    monkeypatch, secondary_key, expected_reason, exact_reason
):
    import re

    real_search = re.search

    def guarded_search(pattern, string, flags=0):
        if pattern == secondary_key:
            raise AssertionError(f"re.search should not be called for selective-off secondary key {pattern!r}")
        return real_search(pattern, string, flags=flags)

    content = "Selective lore"
    base = {
        "content": content,
        "keys_json": json.dumps(["mo+n"]),
        "secondary_keys_json": json.dumps([secondary_key]),
        "enabled": 1,
        "regex": 1,
        "probability": 1,
    }
    entries = [
        {**base, "id": "off", "title": "SelectiveOff", "raw_json": '{"selective": false}'},
        {**base, "id": "on", "title": "SelectiveOn", "raw_json": '{"selective": true}'},
        {**base, "id": "default", "title": "SelectiveDefault"},
    ]

    with monkeypatch.context() as mp:
        mp.setattr("plugins.hermes_tavern.lorebook.re.search", guarded_search)
        off_only = match_lorebook_entries([entries[0]], "moon")

    assert [(item.entry_id, item.reason) for item in off_only.matches] == [("off", "key match: mo+n")]
    assert [module.name for module in modules_from_lore_matches(off_only)] == ["lore:SelectiveOff"]
    assert not off_only.excluded

    recorded_patterns: list[str] = []

    def spy_search(pattern, string, flags=0):
        recorded_patterns.append(pattern)
        return real_search(pattern, string, flags=flags)

    with monkeypatch.context() as mp:
        mp.setattr("plugins.hermes_tavern.lorebook.re.search", spy_search)
        result = match_lorebook_entries(entries, "moon")
    modules = modules_from_lore_matches(result)

    assert recorded_patterns == ["mo+n", "mo+n", secondary_key, "mo+n", secondary_key]
    assert [(item.entry_id, item.reason) for item in result.matches] == [("off", "key match: mo+n")]
    assert [module.name for module in modules] == ["lore:SelectiveOff"]
    assert [item.entry_id for item in result.excluded] == ["on", "default"]
    for item in result.excluded:
        if exact_reason:
            assert item.reason == expected_reason
        else:
            assert item.reason.startswith(expected_reason)
        assert item.module is None
        assert content not in item.reason
        assert content not in item.title
    assert all(content not in line for line in result.debug)


@pytest.mark.parametrize(
    ("raw_json", "probe", "matched", "reason"),
    [
        pytest.param(None, "moon night", True, "key match: moon", id="omitted-hit"),
        pytest.param(None, "moon", False, "secondary key filter miss", id="omitted-miss"),
        pytest.param("{\"selectiveLogic\": 0}", "moon night", True, "key match: moon", id="any-hit"),
        pytest.param("{\"selectiveLogic\": 0}", "moon", False, "secondary key filter miss", id="any-miss"),
        pytest.param("{\"selective\": true}", "moon night", True, "key match: moon", id="selective-true-hit"),
        pytest.param("{\"selective\": true}", "moon", False, "secondary key filter miss", id="selective-true-miss"),
        pytest.param("{\"selectiveLogic\": 3}", "moon night sky", True, "key match: moon", id="all-hit"),
        pytest.param("{\"selectiveLogic\": 3}", "moon night", False, "secondary key filter miss (all)", id="all-miss"),
        pytest.param("{\"selectiveLogic\": 2}", "moon", True, "key match: moon", id="not-any-hit"),
        pytest.param("{\"selectiveLogic\": 2}", "moon night", False, "secondary key filter miss (not any)", id="not-any-miss"),
        pytest.param("{\"selectiveLogic\": 1}", "moon night", True, "key match: moon", id="not-all-hit"),
        pytest.param(
            "{\"selectiveLogic\": 1}",
            "moon night sky",
            False,
            "secondary key filter miss (not all)",
            id="not-all-miss",
        ),
        pytest.param(
            "{\"selective\": false, \"selectiveLogic\": 2}",
            "moon night",
            True,
            "key match: moon",
            id="selective-off-ignores-logic",
        ),
        pytest.param("{\"selectiveLogic\": true}", "moon night", True, "key match: moon", id="bool-stays-any"),
        pytest.param("{\"selectiveLogic\": true}", "moon", False, "secondary key filter miss", id="bool-stays-any-miss"),
        pytest.param("\"AND_ALL\"", "moon night", True, "key match: moon", id="string-stays-any"),
        pytest.param("\"AND_ALL\"", "moon", False, "secondary key filter miss", id="string-stays-any-miss"),
    ],
)
def test_lorebook_persisted_selective_logic(raw_json, probe, matched, reason):
    entry = {
        "id": "logic",
        "title": "Logic",
        "content": "Selective lore",
        "keys_json": json.dumps(["moon"]),
        "secondary_keys_json": json.dumps(["night", "sky"]),
        "enabled": 1,
        "probability": 1,
    }
    if raw_json is not None:
        entry["raw_json"] = raw_json

    result = match_lorebook_entries([entry], probe)

    if matched:
        assert [(item.entry_id, item.reason) for item in result.matches] == [("logic", reason)]
        assert not result.excluded
    else:
        assert not result.matches
        assert [(item.entry_id, item.reason) for item in result.excluded] == [("logic", reason)]


def test_lorebook_not_any_secondary_regex_rejection_is_not_inverted(monkeypatch):
    import re

    real_search = re.search

    def guarded_search(pattern, string, flags=0):
        if pattern == "(a+)+":
            raise AssertionError("re.search should not be called for rejected secondary key '(a+)+'")
        return real_search(pattern, string, flags=flags)

    monkeypatch.setattr("plugins.hermes_tavern.lorebook.re.search", guarded_search)
    entry = {
        "id": "logic",
        "title": "Logic",
        "content": "Selective lore",
        "keys_json": json.dumps(["moon"]),
        "secondary_keys_json": json.dumps(["(a+)+"]),
        "raw_json": '{"selectiveLogic": 2}',
        "enabled": 1,
        "regex": 1,
        "probability": 1,
    }

    result = match_lorebook_entries([entry], "moon")

    assert not result.matches
    assert [(item.entry_id, item.reason) for item in result.excluded] == [
        ("logic", "regex rejected: nested quantifier"),
    ]


@pytest.mark.parametrize("keyword", ("regex error", "regex rejected"))
@pytest.mark.parametrize("regex", (False, True))
@pytest.mark.parametrize("key_position", ("primary", "secondary"))
def test_lorebook_error_prefix_keyword_public_boundary(keyword, regex, key_position):
    """Keys that share a regex error-reason prefix follow ordinary key matching."""
    if key_position == "secondary":
        primary_key = "moon"
        keys_json = json.dumps(["moon"])
        secondary_keys_json = json.dumps([keyword])
        miss_reason = "secondary key filter miss"
    else:
        primary_key = keyword
        keys_json = json.dumps([keyword])
        secondary_keys_json = json.dumps([])
        miss_reason = "no primary key match"
    entry = {
        "id": "boundary",
        "title": "Boundary",
        "content": "Lore text.",
        "enabled": 1,
        "probability": 1,
        "regex": regex,
        "keys_json": keys_json,
        "secondary_keys_json": secondary_keys_json,
    }

    matched = match_lorebook_entries([entry], "moon REGEX ERROR; REGEX REJECTED")
    modules = modules_from_lore_matches(matched)

    assert [item.entry_id for item in matched.matches] == ["boundary"]
    assert not matched.excluded
    assert matched.matches[0].reason == f"key match: {primary_key}"
    assert [module.content for module in modules] == ["Lore text."]

    missed = match_lorebook_entries([entry], "moon")

    assert not missed.matches
    assert modules_from_lore_matches(missed) == []
    assert [item.reason for item in missed.excluded] == [miss_reason]


@pytest.mark.parametrize("key_position", ("primary", "secondary"))
def test_lorebook_regex_repeat_overflow_is_excluded(key_position):
    """Oversized regex repeats are excluded without dropping a healthy companion."""
    pattern = "a{99999999999999999999}"
    if key_position == "secondary":
        primary_key = "moon"
        keys_json = json.dumps(["moon"])
        secondary_keys_json = json.dumps([pattern])
    else:
        primary_key = pattern
        keys_json = json.dumps([pattern])
        secondary_keys_json = json.dumps([])
    overflow = {
        "id": "overflow",
        "title": "Overflow",
        "content": "Overflow lore",
        "enabled": 1,
        "probability": 1,
        "regex": 1,
        "keys_json": keys_json,
        "secondary_keys_json": secondary_keys_json,
    }
    healthy = {
        "id": "healthy",
        "title": "Healthy",
        "content": "Healthy repeat",
        "enabled": 1,
        "probability": 1,
        "regex": 1,
        "keys_json": json.dumps(["a{2}"]),
        "secondary_keys_json": json.dumps([]),
    }

    result = match_lorebook_entries([overflow, healthy], "moon aaa")
    modules = modules_from_lore_matches(result)

    assert [(item.entry_id, item.matched) for item in result.matches] == [("healthy", True)]
    assert [module.content for module in modules] == ["Healthy repeat"]
    assert len(result.excluded) == 1
    assert result.excluded[0].entry_id == "overflow"
    assert result.excluded[0].matched is False
    assert result.excluded[0].module is None
    assert result.excluded[0].reason and result.excluded[0].reason.startswith("regex error: ")

    literal = match_lorebook_entries(
        [{
            "id": "literal",
            "title": "Literal",
            "content": "Literal lore",
            "enabled": 1,
            "probability": 1,
            "regex": False,
            "keys_json": keys_json,
            "secondary_keys_json": secondary_keys_json,
        }],
        f"moon aaa {pattern}",
    )
    literal_modules = modules_from_lore_matches(literal)

    assert [(item.entry_id, item.matched, item.reason) for item in literal.matches] == [
        ("literal", True, f"key match: {primary_key}"),
    ]
    assert [module.content for module in literal_modules] == ["Literal lore"]
    assert not literal.excluded


@pytest.mark.parametrize("key_position", ("primary", "secondary"))
def test_lorebook_regex_recursion_error_is_excluded(key_position, monkeypatch):
    """RecursionError from regex search is excluded without dropping a healthy companion."""
    sentinel = "trigger"
    if key_position == "secondary":
        primary_key = "moon"
        keys_json = json.dumps(["moon"])
        secondary_keys_json = json.dumps([sentinel])
    else:
        primary_key = sentinel
        keys_json = json.dumps([sentinel])
        secondary_keys_json = json.dumps([])
    import plugins.hermes_tavern.lorebook as lorebook_module

    real_search = lorebook_module.re.search
    search_calls = {"count": 0}

    def controlled_search(*args, **kwargs):
        search_calls["count"] += 1
        pattern = args[0] if args else kwargs["pattern"]
        if pattern == sentinel:
            raise RecursionError("controlled regex recursion failure")
        return real_search(*args, **kwargs)

    monkeypatch.setattr("plugins.hermes_tavern.lorebook.re.search", controlled_search)
    failing = {
        "id": "failing",
        "title": "Failing",
        "content": "Failing lore",
        "enabled": 1,
        "probability": 1,
        "regex": 1,
        "keys_json": keys_json,
        "secondary_keys_json": secondary_keys_json,
    }
    healthy = {
        "id": "healthy",
        "title": "Healthy",
        "content": "Healthy repeat",
        "enabled": 1,
        "probability": 1,
        "regex": 1,
        "keys_json": json.dumps(["a{2}"]),
        "secondary_keys_json": json.dumps([]),
    }

    result = match_lorebook_entries([failing, healthy], "moon aaa trigger")
    modules = modules_from_lore_matches(result)

    assert [(item.entry_id, item.matched) for item in result.matches] == [("healthy", True)]
    assert [module.content for module in modules] == ["Healthy repeat"]
    assert len(result.excluded) == 1
    assert result.excluded[0].entry_id == "failing"
    assert result.excluded[0].matched is False
    assert result.excluded[0].module is None
    assert result.excluded[0].reason == "regex error: controlled regex recursion failure"
    expected_debug = "excluded Failing: regex error: controlled regex recursion failure"
    if key_position == "secondary":
        expected_debug += " | selective-logic=any"
    assert expected_debug in result.debug

    calls_before_literal = search_calls["count"]
    literal = match_lorebook_entries(
        [{
            "id": "literal",
            "title": "Literal",
            "content": "Literal lore",
            "enabled": 1,
            "probability": 1,
            "regex": False,
            "keys_json": keys_json,
            "secondary_keys_json": secondary_keys_json,
        }],
        "moon aaa trigger",
    )
    literal_modules = modules_from_lore_matches(literal)

    assert search_calls["count"] == calls_before_literal
    assert [(item.entry_id, item.matched, item.reason) for item in literal.matches] == [
        ("literal", True, f"key match: {primary_key}"),
    ]
    assert [module.content for module in literal_modules] == ["Literal lore"]
    assert not literal.excluded


@pytest.mark.parametrize("pattern", ("(?a)(?u)moon", "(?u)(?a)moon"))
@pytest.mark.parametrize("key_position", ("primary", "secondary"))
def test_lorebook_regex_incompatible_inline_flags_are_excluded(pattern, key_position):
    """Incompatible global inline flags are excluded without dropping a healthy companion."""
    if key_position == "secondary":
        primary_key = "moon"
        keys_json = json.dumps(["moon"])
        secondary_keys_json = json.dumps([pattern])
    else:
        primary_key = pattern
        keys_json = json.dumps([pattern])
        secondary_keys_json = json.dumps([])
    incompatible = {
        "id": "incompatible",
        "title": "Incompatible",
        "content": "Incompatible lore",
        "enabled": 1,
        "probability": 1,
        "regex": 1,
        "keys_json": keys_json,
        "secondary_keys_json": secondary_keys_json,
    }
    healthy = {
        "id": "healthy",
        "title": "Healthy",
        "content": "Healthy repeat",
        "enabled": 1,
        "probability": 1,
        "regex": 1,
        "keys_json": json.dumps(["a{2}"]),
        "secondary_keys_json": json.dumps([]),
    }

    result = match_lorebook_entries([incompatible, healthy], "moon aaa")
    modules = modules_from_lore_matches(result)
    reason = result.excluded[0].reason
    prefix = "regex error: "

    assert [(item.entry_id, item.matched) for item in result.matches] == [("healthy", True)]
    assert [module.content for module in modules] == ["Healthy repeat"]
    assert len(result.excluded) == 1
    assert result.excluded[0].entry_id == "incompatible"
    assert result.excluded[0].matched is False
    assert result.excluded[0].module is None
    assert reason.startswith(prefix)
    assert reason[len(prefix):]
    expected_debug = f"excluded Incompatible: {reason}"
    if key_position == "secondary":
        expected_debug += " | selective-logic=any"
    assert expected_debug in result.debug

    literal = match_lorebook_entries(
        [{
            "id": "literal",
            "title": "Literal",
            "content": "Literal lore",
            "enabled": 1,
            "probability": 1,
            "regex": False,
            "keys_json": keys_json,
            "secondary_keys_json": secondary_keys_json,
        }],
        f"moon aaa {pattern}",
    )
    literal_modules = modules_from_lore_matches(literal)

    assert [(item.entry_id, item.matched, item.reason) for item in literal.matches] == [
        ("literal", True, f"key match: {primary_key}"),
    ]
    assert [module.content for module in literal_modules] == ["Literal lore"]
    assert not literal.excluded


@pytest.mark.parametrize("pattern", ("(?a)moon", "(?u)moon", "(?a:moon)(?u:rise)"))
def test_lorebook_regex_valid_inline_flags_match(pattern):
    """Compatible inline flags still match case-insensitively and stay included."""
    entry = {
        "id": "flags",
        "title": "Flags",
        "content": "Flag lore",
        "enabled": 1,
        "probability": 1,
        "regex": 1,
        "keys_json": json.dumps([pattern]),
        "secondary_keys_json": json.dumps([]),
    }

    result = match_lorebook_entries([entry], "MOONRISE")
    modules = modules_from_lore_matches(result)

    assert [(item.entry_id, item.matched, item.reason) for item in result.matches] == [
        ("flags", True, f"key match: {pattern}"),
    ]
    assert [module.content for module in modules] == ["Flag lore"]
    assert not result.excluded
    assert not any(item.startswith("regex error: ") for item in result.debug)


def test_lorebook_regex_unexpected_runtime_error_propagates(monkeypatch):
    """Runtime errors outside regex containment propagate unchanged."""
    failure = RuntimeError("unexpected search failure")

    def fail_search(*args, **kwargs):
        raise failure

    monkeypatch.setattr("plugins.hermes_tavern.lorebook.re.search", fail_search)

    with pytest.raises(RuntimeError) as caught:
        match_lorebook_entries(
            [{
                "id": "runtime",
                "title": "Runtime",
                "content": "Runtime lore",
                "enabled": 1,
                "probability": 1,
                "regex": 1,
                "keys_json": json.dumps(["a{2}"]),
                "secondary_keys_json": json.dumps([]),
            }],
            "aaa",
        )

    assert caught.value is failure


@pytest.mark.parametrize("key_position", ("primary", "secondary"))
@pytest.mark.parametrize("malformed_order", ("before", "after"))
def test_lorebook_regex_malformed_key_order_is_excluded(key_position, malformed_order):
    """A malformed regex in the same key list excludes the entry in either order."""
    malformed = "["
    valid = "moon"
    ordered = [malformed, valid] if malformed_order == "before" else [valid, malformed]
    if key_position == "secondary":
        keys_json = json.dumps(["moon"])
        secondary_keys_json = json.dumps(ordered)
    else:
        keys_json = json.dumps(ordered)
        secondary_keys_json = json.dumps([])
    broken = {
        "id": "malformed",
        "title": "Malformed",
        "content": "Malformed lore",
        "enabled": 1,
        "probability": 1,
        "regex": 1,
        "keys_json": keys_json,
        "secondary_keys_json": secondary_keys_json,
    }
    healthy = {
        "id": "healthy",
        "title": "Healthy",
        "content": "Healthy repeat",
        "enabled": 1,
        "probability": 1,
        "regex": 1,
        "keys_json": json.dumps(["a{2}"]),
        "secondary_keys_json": json.dumps([]),
    }

    result = match_lorebook_entries([broken, healthy], "moon aaa")
    modules = modules_from_lore_matches(result)
    malformed_excluded = [item for item in result.excluded if item.entry_id == "malformed"]

    assert [(item.entry_id, item.matched) for item in result.matches] == [("healthy", True)]
    assert [module.content for module in modules] == ["Healthy repeat"]
    assert len(result.excluded) == 1
    assert len(malformed_excluded) == 1
    excluded = malformed_excluded[0]
    reason = excluded.reason
    prefix = "regex error: "
    assert excluded.matched is False
    assert excluded.module is None
    assert reason.startswith(prefix)
    assert reason[len(prefix):]
    expected_debug = f"excluded Malformed: {reason}"
    if key_position == "secondary":
        expected_debug += " | selective-logic=any"
    assert expected_debug in result.debug


@pytest.mark.parametrize(
    ("keys", "first_key"),
    (
        (("moon", "rises"), "moon"),
        (("rises", "moon"), "rises"),
    ),
)
def test_lorebook_regex_first_matching_key_names_reason(keys, first_key):
    """When several valid regex keys match, the reason names the first matching key."""
    result = match_lorebook_entries(
        [{
            "id": "ordered",
            "title": "Ordered",
            "content": "Ordered lore",
            "enabled": 1,
            "probability": 1,
            "regex": 1,
            "keys_json": json.dumps(list(keys)),
            "secondary_keys_json": json.dumps([]),
        }],
        "The moon rises.",
    )
    modules = modules_from_lore_matches(result)

    assert [(item.entry_id, item.matched, item.reason) for item in result.matches] == [
        ("ordered", True, f"key match: {first_key}"),
    ]
    assert [module.content for module in modules] == ["Ordered lore"]
    assert not result.excluded


_LORE_BODY = "SECRET_LORE_BODY_SENTINEL_NEVER_SHOW"
_NESTED_KEY = "(a+)+"
_OVERLONG_KEY = "b" * 257


@pytest.mark.parametrize(
    ("row", "expected"),
    [
        pytest.param({}, 1.0, id="missing"),
        pytest.param({"probability": None}, 1.0, id="none"),
        pytest.param({"probability": "nope"}, 1.0, id="non-numeric"),
        pytest.param({"probability": float("nan")}, 1.0, id="nan"),
        pytest.param({"probability": float("inf")}, 1.0, id="infinity"),
        pytest.param({"probability": float("-inf")}, 1.0, id="negative-infinity"),
        pytest.param({"probability": 10**400}, 1.0, id="overflow"),
        pytest.param({"probability": -(10**400)}, 1.0, id="negative-overflow"),
        pytest.param({"probability": 0}, 0.0, id="zero"),
        pytest.param({"probability": -0.2}, -0.2, id="negative"),
        pytest.param({"probability": "0.5"}, 0.5, id="numeric-string"),
        pytest.param({"probability": 0, "raw_json": {"useProbability": False}}, 1.0, id="dict-flag-false"),
        pytest.param({"probability": 0, "raw_json": '{"useProbability": false}'}, 1.0, id="json-flag-false"),
        pytest.param({"probability": 0.4, "raw_json": {"useProbability": False}}, 1.0, id="partial-chance-flag-false"),
        pytest.param({"probability": 1, "raw_json": {"useProbability": False}}, 1.0, id="certain-flag-false-unchanged"),
        pytest.param({"probability": 0, "raw_json": {"useProbability": True}}, 0.0, id="flag-true"),
        pytest.param({"probability": 0, "raw_json": {"useProbability": "false"}}, 0.0, id="string-false"),
        pytest.param({"probability": 0, "raw_json": {"useProbability": 0}}, 0.0, id="zero-flag"),
        pytest.param({"probability": 0, "raw_json": "invalid"}, 0.0, id="invalid-json"),
        pytest.param({"probability": 0, "raw_json": "[]"}, 0.0, id="json-array"),
        pytest.param({"probability": 0, "raw_json": None}, 0.0, id="null-raw"),
    ],
)
def test_effective_lore_probability_preserves_float_and_use_probability_false(row, expected):
    """Chance parsing stays on _float, and only boolean false disables the roll."""
    assert effective_lore_probability(row) == expected


@pytest.mark.parametrize(
    ("content", "probability", "raw_json", "keys", "secondary_keys", "expected_reason", "expected_scanned", "expected_searched"),
    [
        pytest.param(
            "", 0, None, (_NESTED_KEY,), (_OVERLONG_KEY,),
            "empty content", (), (),
            id="blank-precedes-zero-probability-and-both-patterns",
        ),
        pytest.param(
            " \n\t ", 1, None, ("moon",), (_NESTED_KEY,),
            "empty content", (), (),
            id="whitespace-precedes-secondary-nested",
        ),
        pytest.param(
            _LORE_BODY, 0, None, (_OVERLONG_KEY,), (_NESTED_KEY,),
            "probability=0", (), (),
            id="zero-precedes-primary-overlong",
        ),
        pytest.param(
            _LORE_BODY, -0.25, {"useProbability": True}, ("moon",), (_OVERLONG_KEY,),
            "probability=0", (), (),
            id="negative-precedes-secondary-overlong",
        ),
        pytest.param(
            _LORE_BODY, 0, {"useProbability": "false"}, (_NESTED_KEY,), (_OVERLONG_KEY,),
            "probability=0", (), (),
            id="string-false-does-not-enable-roll-bypass",
        ),
        pytest.param(
            _LORE_BODY, 0, '{"useProbability": false}', (_NESTED_KEY, _OVERLONG_KEY), ("(b+)+",),
            "regex rejected: nested quantifier", (_NESTED_KEY,), (),
            id="zero-with-use-probability-false-reports-first-primary",
        ),
        pytest.param(
            _LORE_BODY, 0, '{"useProbability": false}', ("moon",), (_OVERLONG_KEY,),
            "regex rejected: pattern too long", ("moon", _OVERLONG_KEY), ("moon",),
            id="zero-with-use-probability-false-reports-secondary-overlong",
        ),
        pytest.param(
            _LORE_BODY, 0.4, None, (_OVERLONG_KEY,), (_NESTED_KEY,),
            "regex rejected: pattern too long", (_OVERLONG_KEY,), (),
            id="positive-probability-primary-overlong-precedes-secondary",
        ),
        pytest.param(
            _LORE_BODY, 1, {"useProbability": False}, ("moon",), (_NESTED_KEY,),
            "regex rejected: nested quantifier", ("moon", _NESTED_KEY), ("moon",),
            id="positive-probability-reports-secondary-nested",
        ),
        pytest.param(
            _LORE_BODY, 10**400, None, (_NESTED_KEY,), (),
            "regex rejected: nested quantifier", (_NESTED_KEY,), (),
            id="overflow-probability-still-uses-float-default",
        ),
        pytest.param(
            _LORE_BODY, 1, None, (_NESTED_KEY,), ("moon", ["moon"]),
            "invalid key nesting", (), (),
            id="nested-secondary-precedes-rejected-primary",
        ),
    ],
)
def test_lorebook_matcher_regex_rejection_follows_activation_eligibility(
    monkeypatch,
    content,
    probability,
    raw_json,
    keys,
    secondary_keys,
    expected_reason,
    expected_scanned,
    expected_searched,
):
    """Blank content and a non-positive chance are decided before any key scan."""
    import re

    from plugins.hermes_tavern.lorebook import regex_key_rejection_reason

    scanned: list[str] = []
    searched: list[str] = []
    real_search = re.search

    def spy_reason(key: str) -> str | None:
        scanned.append(key)
        return regex_key_rejection_reason(key)

    def spy_search(pattern, string, flags=0):
        searched.append(pattern)
        return real_search(pattern, string, flags)

    row = {
        "id": "gate",
        "title": "Gate",
        "content": content,
        "enabled": 1,
        "regex": 1,
        "probability": probability,
        "keys_json": json.dumps(list(keys)),
        "secondary_keys_json": json.dumps(list(secondary_keys)),
    }
    if raw_json is not None:
        row["raw_json"] = raw_json

    def forbid_compile(*args, **kwargs):
        raise AssertionError("match must not compile user regexes for these rows")

    monkeypatch.setattr("plugins.hermes_tavern.lorebook.regex_key_rejection_reason", spy_reason)
    monkeypatch.setattr("plugins.hermes_tavern.lorebook.re.search", spy_search)
    monkeypatch.setattr("plugins.hermes_tavern.lorebook.re.compile", forbid_compile)

    result = match_lorebook_entries([row], "moon")

    assert not result.matches
    assert modules_from_lore_matches(result) == []
    assert [(item.entry_id, item.reason) for item in result.excluded] == [("gate", expected_reason)]
    suffix = ""
    if result.excluded[0].secondary_filter_reached:
        suffix = " | selective-logic=any"
    assert result.debug == (f"excluded Gate: {expected_reason}{suffix}",)
    assert scanned == list(expected_scanned)
    assert searched == list(expected_searched)
    assert _LORE_BODY not in result.excluded[0].reason
    assert _LORE_BODY not in "\n".join(result.debug)
    assert "regex error" not in result.excluded[0].reason


_INVALID_NESTED_SECONDARY = ["moon", ["moon"]]


@pytest.mark.parametrize(
    (
        "keys",
        "regex",
        "enabled",
        "constant",
        "content",
        "probability",
        "raw_json",
        "matched",
        "expected_reason",
    ),
    [
        pytest.param(
            ["moon"], 0, 1, 0, _LORE_BODY, 1, None,
            False, "invalid key nesting",
            id="literal-primary",
        ),
        pytest.param(
            [], 1, 1, 0, _LORE_BODY, 1, None,
            False, "invalid key nesting",
            id="empty-primary",
        ),
        pytest.param(
            ["moon"], 0, 1, 0, _LORE_BODY, 1, {"selective": False},
            True, "key match: moon",
            id="selective-off",
        ),
        pytest.param(
            ["moon"], 0, 0, 0, _LORE_BODY, 1, None,
            False, "disabled",
            id="disabled",
        ),
        pytest.param(
            ["moon"], 0, 1, 1, _LORE_BODY, 1, None,
            True, "constant",
            id="constant",
        ),
        pytest.param(
            ["moon"], 0, 1, 0, " \n\t ", 1, None,
            False, "empty content",
            id="blank",
        ),
        pytest.param(
            ["moon"], 0, 1, 0, _LORE_BODY, 0, None,
            False, "probability=0",
            id="probability-zero",
        ),
    ],
)
def test_lorebook_invalid_secondary_nesting_for_literal_and_empty_primary(
    monkeypatch,
    keys,
    regex,
    enabled,
    constant,
    content,
    probability,
    raw_json,
    matched,
    expected_reason,
):
    """Invalid nested secondaries reject before regex scans, including literal and empty primaries."""
    import re

    from plugins.hermes_tavern.lorebook import regex_key_rejection_reason

    scanned: list[str] = []
    searched: list[str] = []
    real_search = re.search

    def spy_reason(key: str) -> str | None:
        scanned.append(key)
        return regex_key_rejection_reason(key)

    def spy_search(pattern, string, flags=0):
        searched.append(pattern)
        return real_search(pattern, string, flags)

    def forbid_compile(*args, **kwargs):
        raise AssertionError("invalid secondary nesting must not compile user regexes")

    row = {
        "id": "nest",
        "title": "Nest",
        "content": content,
        "enabled": enabled,
        "constant": constant,
        "regex": regex,
        "probability": probability,
        "keys_json": json.dumps(keys),
        "secondary_keys_json": json.dumps(_INVALID_NESTED_SECONDARY),
    }
    if raw_json is not None:
        row["raw_json"] = raw_json

    monkeypatch.setattr("plugins.hermes_tavern.lorebook.regex_key_rejection_reason", spy_reason)
    monkeypatch.setattr("plugins.hermes_tavern.lorebook.re.search", spy_search)
    monkeypatch.setattr("plugins.hermes_tavern.lorebook.re.compile", forbid_compile)

    result = match_lorebook_entries([row], "The moon rises.")

    if matched:
        assert [(item.entry_id, item.reason) for item in result.matches] == [("nest", expected_reason)]
        assert result.excluded == ()
        suffix = ""
        if result.matches[0].secondary_filter_reached:
            suffix = (
                " | secondary-filter=off"
                if raw_json == {"selective": False}
                else " | selective-logic=any"
            )
        assert result.debug == (f"matched Nest: {expected_reason}{suffix}",)
        assert [module.content for module in modules_from_lore_matches(result)] == [content]
    else:
        assert result.matches == ()
        assert modules_from_lore_matches(result) == []
        assert [(item.entry_id, item.reason) for item in result.excluded] == [("nest", expected_reason)]
        suffix = ""
        if result.excluded[0].secondary_filter_reached:
            suffix = " | selective-logic=any"
        assert result.debug == (f"excluded Nest: {expected_reason}{suffix}",)
    assert scanned == []
    assert searched == []
    assert "regex error" not in expected_reason
    assert _LORE_BODY not in expected_reason
    assert _LORE_BODY not in "\n".join(result.debug)



def test_lorebook_match_debug_keeps_duplicate_ids_row_association():
    entries = [
        {
            "id": "duplicate",
            "title": "Selective off",
            "content": "Off lore",
            "keys_json": json.dumps(["moon"]),
            "secondary_keys_json": json.dumps(["night"]),
            "enabled": 1,
            "probability": 1,
            "priority": 2,
            "raw_json": {"selective": False, "selectiveLogic": 3},
        },
        {
            "id": "duplicate",
            "title": "Selective all",
            "content": "All lore",
            "keys_json": json.dumps(["moon"]),
            "secondary_keys_json": json.dumps(["night"]),
            "enabled": 1,
            "probability": 1,
            "priority": 1,
            "raw_json": {"selectiveLogic": 3},
        },
    ]

    result = match_lorebook_entries(entries, "moon")

    assert result.debug == (
        "matched Selective off: key match: moon | secondary-filter=off",
        "excluded Selective all: secondary key filter miss (all) | selective-logic=all",
    )


@pytest.mark.asyncio
async def test_lore_runtime_test_keeps_duplicate_ids_row_association():
    entries = [
        {
            "id": "duplicate",
            "title": "Selective off",
            "content": "Off lore",
            "keys_json": json.dumps(["moon"]),
            "secondary_keys_json": json.dumps(["night"]),
            "enabled": 1,
            "probability": 1,
            "priority": 2,
            "raw_json": {"selective": False, "selectiveLogic": 3},
        },
        {
            "id": "duplicate",
            "title": "Selective all",
            "content": "All lore",
            "keys_json": json.dumps(["moon"]),
            "secondary_keys_json": json.dumps(["night"]),
            "enabled": 1,
            "probability": 1,
            "priority": 1,
            "raw_json": {"selectiveLogic": 3},
        },
    ]
    event = SimpleNamespace(
        source=SimpleNamespace(
            platform="telegram", chat_id="chat", thread_id=None, user_id="user",
        )
    )

    class Store:
        def get_active_session(self, session_key):
            assert session_key == "telegram:chat:chat:thread:main:user:user"
            return {"lorebook_id": "book"}

        def list_lorebook_entries(self, lorebook_id):
            assert lorebook_id == "book"
            return entries

    result = runtime_lore.lore_test(
        SimpleNamespace(store=Store()),
        RPCommand("lore", ["test", "moon"], "/rp lore test moon"),
        event,
    )
    lines = result.splitlines()
    assert "  + Selective off: key match: moon | secondary-filter=off | position=before_char" in lines
    assert "  - Selective all: secondary key filter miss (all) | selective-logic=all | position=before_char" in lines


def test_lorebook_match_debug_appends_secondary_filter_state_after_filter():
    """Debug lines gain the lore-test suffix only after secondary filtering."""
    body = "SECRET_DEBUG_BODY"
    filler = "budget " * 80
    entries = [
        {
            "id": "hit",
            "title": "Hit",
            "content": "Hit lore",
            "keys_json": json.dumps(["moon"]),
            "secondary_keys_json": json.dumps(["night"]),
            "enabled": 1,
            "probability": 1,
            "priority": 5,
            "raw_json": {"selectiveLogic": 3},
        },
        {
            "id": "miss",
            "title": "Miss",
            "content": body,
            "keys_json": json.dumps(["moon"]),
            "secondary_keys_json": json.dumps(["night"]),
            "enabled": 1,
            "probability": 1,
            "priority": 4,
            "raw_json": {"selectiveLogic": 1},
        },
        {
            "id": "off",
            "title": "Off",
            "content": "Off lore",
            "keys_json": json.dumps(["moon"]),
            "secondary_keys_json": json.dumps(["night"]),
            "enabled": 1,
            "probability": 1,
            "priority": 3,
            "raw_json": {"selective": False, "selectiveLogic": 2},
        },
        {
            "id": "chance",
            "title": "Chance",
            "content": "Chance lore",
            "keys_json": json.dumps(["moon"]),
            "secondary_keys_json": json.dumps(["night"]),
            "enabled": 1,
            "probability": 0.5,
            "priority": 2,
            "raw_json": {"selectiveLogic": 0},
        },
        {
            "id": "budget",
            "title": "Budget",
            "content": filler,
            "keys_json": json.dumps(["moon"]),
            "secondary_keys_json": json.dumps(["night"]),
            "enabled": 1,
            "probability": 1,
            "priority": 1,
            "raw_json": {"selectiveLogic": 0},
        },
        {
            "id": "disabled",
            "title": "Disabled",
            "content": body,
            "keys_json": json.dumps(["moon"]),
            "secondary_keys_json": json.dumps(["night"]),
            "enabled": 0,
            "probability": 1,
            "raw_json": {"selectiveLogic": 3},
        },
        {
            "id": "empty",
            "title": "Empty",
            "content": "   ",
            "keys_json": json.dumps(["moon"]),
            "secondary_keys_json": json.dumps(["night"]),
            "enabled": 1,
            "probability": 1,
            "raw_json": {"selectiveLogic": 3},
        },
        {
            "id": "zero",
            "title": "Zero",
            "content": body,
            "keys_json": json.dumps(["moon"]),
            "secondary_keys_json": json.dumps(["night"]),
            "enabled": 1,
            "probability": 0,
            "raw_json": {"selectiveLogic": 3},
        },
        {
            "id": "constant",
            "title": "Constant",
            "content": "Constant lore",
            "keys_json": json.dumps(["moon"]),
            "secondary_keys_json": json.dumps(["night"]),
            "enabled": 1,
            "constant": 1,
            "probability": 1,
            "priority": 6,
            "raw_json": {"selective": False, "selectiveLogic": 3},
        },
        {
            "id": "nokeys",
            "title": "NoKeys",
            "content": body,
            "keys_json": json.dumps([]),
            "secondary_keys_json": json.dumps(["night"]),
            "enabled": 1,
            "probability": 1,
            "raw_json": {"selectiveLogic": 3},
        },
        {
            "id": "primary",
            "title": "Primary",
            "content": body,
            "keys_json": json.dumps(["tide"]),
            "secondary_keys_json": json.dumps(["night"]),
            "enabled": 1,
            "probability": 1,
            "raw_json": {"selectiveLogic": 3},
        },
        {
            "id": "regex",
            "title": "Regex",
            "content": body,
            "keys_json": json.dumps(["(a+)+" ]),
            "secondary_keys_json": json.dumps(["night"]),
            "enabled": 1,
            "regex": 1,
            "probability": 1,
            "raw_json": {"selectiveLogic": 3},
        },
    ]

    class _Miss:
        def random(self):
            return 1.0

    result = match_lorebook_entries(
        entries, "moon night", token_budget=8, rng=_Miss(),
    )
    debug = "\n".join(result.debug)

    assert "matched Constant: constant" in result.debug
    assert "matched Hit: key match: moon | selective-logic=all" in result.debug
    assert "matched Off: key match: moon | secondary-filter=off" in result.debug
    assert "excluded Miss: secondary key filter miss (not all) | selective-logic=not-all" in result.debug
    assert "excluded Chance: probability miss (0.5) | selective-logic=any" in result.debug
    assert "excluded Budget: token budget exceeded | selective-logic=any" in result.debug
    assert "excluded Disabled: disabled" in result.debug
    assert "excluded Empty: empty content" in result.debug
    assert "excluded Zero: probability=0" in result.debug
    assert "excluded NoKeys: no keys" in result.debug
    assert "excluded Primary: no primary key match" in result.debug
    assert "excluded Regex: regex rejected: nested quantifier" in result.debug
    for line in result.debug:
        if line.split(":", 1)[0] in {
            "excluded Disabled",
            "excluded Empty",
            "excluded Zero",
            "matched Constant",
            "excluded NoKeys",
            "excluded Primary",
            "excluded Regex",
        }:
            assert "selective-logic" not in line
            assert "secondary-filter" not in line
    assert body not in debug
    assert filler.strip() not in debug


def test_lorebook_match_debug_locks_probability_miss_when_secondary_filter_off():
    """Selective-off probability misses keep the secondary-filter suffix."""
    entries = [
        {
            "id": "chance-off",
            "title": "Chance Off",
            "content": "Hit",
            "keys_json": json.dumps(["moon"]),
            "secondary_keys_json": json.dumps(["night", "sky"]),
            "enabled": 1,
            "probability": 0.5,
            "raw_json": {"selective": False, "selectiveLogic": 3},
        },
        {
            "id": "zero-off",
            "title": "Zero Off",
            "content": "Hit",
            "keys_json": json.dumps(["moon"]),
            "secondary_keys_json": json.dumps(["night", "sky"]),
            "enabled": 1,
            "probability": 0,
            "raw_json": {"selective": False, "selectiveLogic": 3},
        },
    ]

    class _Miss:
        def random(self):
            return 1.0

    result = match_lorebook_entries(entries, "moon", rng=_Miss())
    assert "excluded Chance Off: probability miss (0.5) | secondary-filter=off" in result.debug
    off_line = next(line for line in result.debug if "Chance Off:" in line)
    assert "selective-logic" not in off_line
    assert "excluded Zero Off: probability=0" in result.debug
    zero_line = next(line for line in result.debug if "Zero Off:" in line)
    assert "secondary-filter" not in zero_line
    assert "selective-logic" not in zero_line
