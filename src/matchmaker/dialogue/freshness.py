"""Keep rendered dialogue and permission decisions bound to their source data."""

from __future__ import annotations

from datetime import date
from hashlib import sha256
import json
from typing import Iterable

from matchmaker.dialogue.model import DialogueState
from matchmaker.profile import Profile


class DialogueRebuildRequired(ValueError):
    """The caller must start a new dialogue with the current profiles."""

    def __init__(self) -> None:
        super().__init__("档案或对话来源已变更，需要重建对话")


def fingerprint(value: object) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return sha256(encoded).hexdigest()


def profile_fingerprints(profile: Profile) -> dict[str, str]:
    return {
        **{f"fact:{key}": fingerprint(fact.model_dump(mode="json", exclude={"verified"}))
           for key, fact in profile.facts.items()},
        "profile_version": fingerprint(profile.profile_version),
        "text:self": fingerprint(profile.texts.self_description),
        "extras": fingerprint([extra.model_dump(mode="json", exclude={"quote"}) for extra in profile.extra_facts]),
        "custom_checks": fingerprint([item.model_dump(mode="json", exclude={"quote"}) for item in profile.custom_checks]),
    }


def state_fingerprint(state: DialogueState) -> str:
    return fingerprint(state.model_dump(mode="json", exclude={"content_fingerprint"}))


def assert_current(state: DialogueState, profiles: Iterable[Profile], as_of: date,
                   *, allowed_updates: set[tuple[str, str]] | None = None) -> None:
    if (state.source_year != as_of.year
            or set(state.source_fingerprints) != {state.a_id, state.b_id}
            or state.content_fingerprint != state_fingerprint(state)):
        raise DialogueRebuildRequired()
    allowed_updates = allowed_updates or set()
    for profile in profiles:
        before = state.source_fingerprints.get(profile.user_id)
        if before is None:
            raise DialogueRebuildRequired()
        current = profile_fingerprints(profile)
        for key in before.keys() | current.keys():
            if before.get(key) != current.get(key) and (profile.user_id, key) not in allowed_updates:
                raise DialogueRebuildRequired()
