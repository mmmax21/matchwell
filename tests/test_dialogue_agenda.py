from pathlib import Path

import pytest
from pydantic import ValidationError

from matchmaker.dialogue import (
    AgendaItem,
    DialogueParams,
    DialogueState,
    DTurn,
    OwnerQuestion,
    build_agenda,
    load_dialogue_config,
)
from tests.dialogue_helpers import DICT, DPARAMS, check, man, woman


def test_pending_fields_become_items_asked_by_the_other_side():
    a, b = woman("w1"), man("m1")
    items = build_agenda({"m1": ["assets_wan", "accepts_pets"]}, a, b, DICT)
    assert [(i.kind, i.asker, i.answerer, i.field) for i in items] == [
        ("field", "w1", "m1", "assets_wan"), ("field", "w1", "m1", "accepts_pets")]   # 按字段字典里的顺序


def test_pending_for_both_sides():
    items = build_agenda({"w1": ["smoking"], "m1": ["has_car"]}, woman("w1"), man("m1"), DICT)
    assert [(i.asker, i.answerer, i.field) for i in items] == [("m1", "w1", "smoking"), ("w1", "m1", "has_car")]


def test_confirmed_custom_checks_are_asked_by_their_owner_and_unconfirmed_are_skipped():
    a = woman("w1", custom_checks=[check("c1", "他介意我经常出差吗", confirmed=True), check("c2", "x", confirmed=False)])
    items = build_agenda({}, a, man("m1"), DICT)
    assert [(i.kind, i.asker, i.answerer, i.check_id) for i in items] == [("custom_check", "w1", "m1", "c1")]


def test_agenda_is_deterministic_and_ids_are_unique():
    a = woman("w1", custom_checks=[check("c1", "他介意我经常出差吗")])
    b = man("m1", custom_checks=[check("c9", "她能接受异地一阵子吗")])
    pending = {"m1": ["has_car", "accepts_pets", "has_car"], "w1": ["drinking"]}
    first, second = build_agenda(pending, a, b, DICT), build_agenda(pending, a, b, DICT)
    assert first == second
    assert [i.id for i in first] == [f"i{n}" for n in range(1, len(first) + 1)]
    kinds = [i.kind for i in first]
    assert kinds == sorted(kinds, key=lambda k: k != "field")          # 字段项排在自定义确认项之前
    assert [i.field for i in first if i.kind == "field"] == ["drinking", "accepts_pets", "has_car"]


def test_unknown_field_in_pending_is_ignored():
    items = build_agenda({"m1": ["no_such_field", "age"], "x9": ["smoking"]}, woman("w1"), man("m1"), DICT)
    assert items == []


def test_dialogue_config_rejects_out_of_range(tmp_path: Path):
    bad = tmp_path / "d.yaml"
    bad.write_text("max_turns_per_side: 0\n", encoding="utf-8")
    with pytest.raises(ValidationError):
        load_dialogue_config(bad)
    with pytest.raises(ValidationError):
        DialogueParams(max_turn_chars=10)
    typo = tmp_path / "typo.yaml"
    typo.write_text("max_turn_char: 100\n", encoding="utf-8")
    with pytest.raises(ValidationError):
        load_dialogue_config(typo)
    unknown = tmp_path / "unknown.yaml"
    unknown.write_text("share_fields: [no_such_field]\n", encoding="utf-8")
    with pytest.raises(ValueError):
        load_dialogue_config(unknown)


def test_shipped_config_covers_every_optional_fact_field():
    optional = [k for k, f in DICT.fields.items() if not f.required_for_pool and f.derived_from is None]
    assert set(optional) <= set(DPARAMS.questions)


def test_state_roundtrips_through_json():
    s = DialogueState(
        a_id="w1", b_id="m1",
        agenda=[AgendaItem(id="i1", kind="field", asker="w1", answerer="m1", field="has_car", status="deferred")],
        turns=[DTurn(speaker="w1", kind="ask", item_id="i1", text="TA 平时开车吗？", refs=["fact:has_pet"])],
        owner_questions=[OwnerQuestion(id="i1-fact", user_id="m1", item_id="i1", kind="fact", field="has_car",
                                       text="有车吗？")],
        approved={"m1": ["religion"]}, status="waiting_owner")
    assert DialogueState.model_validate_json(s.model_dump_json()) == s
