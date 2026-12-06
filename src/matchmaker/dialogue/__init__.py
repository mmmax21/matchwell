"""两个 agent 互相了解（PRD 第 10 节）。流程说明见同目录的 README.md。"""

from matchmaker.dialogue.agenda import build_agenda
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

__all__ = [
    "build_agenda", "AgendaItem", "DialogueState", "Display", "DTurn", "OwnerAnswer", "OwnerQuestion", "Violation",
    "DialogueParams", "QuestionTemplate", "load_dialogue_config",
]
