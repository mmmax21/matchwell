"""两个 agent 互相了解（PRD 第 10 节）。流程说明见同目录的 README.md。"""

from matchmaker.dialogue.agenda import build_agenda
from matchmaker.dialogue.check import SayableMaterial, check_display, check_refs, check_text, sayable_material
from matchmaker.dialogue.display import build_display, match_points
from matchmaker.dialogue.engine import DialogueEngine
from matchmaker.dialogue.freshness import DialogueRebuildRequired
from matchmaker.dialogue.model import (
    AgendaItem,
    DialogueState,
    Display,
    DTurn,
    OwnerAnswer,
    OwnerQuestion,
    Violation,
)
from matchmaker.dialogue.params import DialogueParams, QuestionTemplate, load_dialogue_config
from matchmaker.dialogue.phraser import Phraser
from matchmaker.dialogue.side import SideAgent

__all__ = [
    "build_agenda", "SayableMaterial", "check_display", "check_refs", "check_text", "sayable_material",
    "build_display", "match_points", "DialogueEngine", "DialogueRebuildRequired",
    "AgendaItem", "DialogueState", "Display", "DTurn", "OwnerAnswer", "OwnerQuestion", "Violation",
    "DialogueParams", "QuestionTemplate", "load_dialogue_config", "Phraser", "SideAgent",
]
