"""Local voice commands. These run before any language model."""

from __future__ import annotations

import re

DIFFICULTIES = ("beginner", "easy", "medium", "hard")
PIECES = {"queen": "q", "rook": "r", "bishop": "b", "knight": "n"}


def normalize(text: str) -> str:
    cleaned = text.strip().lower()
    cleaned = cleaned.replace("’", "'")
    cleaned = re.sub(r"[.!?]+$", "", cleaned).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned


def parse_command(text: str) -> dict | None:
    utterance = normalize(text)
    if not utterance:
        return None

    match = re.fullmatch(r"(?:please )?(?:set )?difficulty(?: to)? (beginner|easy|medium|hard)", utterance)
    if match:
        return {"action": "difficulty", "difficulty": match.group(1)}

    match = re.fullmatch(r"(?:please )?switch to (coach|opponent)(?: mode)?", utterance)
    if match:
        return {"action": "mode", "mode": match.group(1)}
    if utterance in {"coach mode", "opponent mode"}:
        return {"action": "mode", "mode": utterance.split()[0]}

    if utterance in {"give me a hint", "hint", "hint please"}:
        return {"action": "hint"}

    if utterance in {"repeat your move", "repeat that", "say that again", "repeat the move"}:
        return {"action": "repeat"}

    if utterance in {
        "take back the full turn",
        "take back my move and yours",
        "undo the turn",
        "undo the full turn",
    }:
        return {"action": "takeback", "plies": 2}
    if utterance in {"take that back", "take back", "undo", "undo that"}:
        return {"action": "takeback", "plies": 1}

    if utterance in {"check my move", "check the board"}:
        return {"action": "check"}

    if utterance in {"confirm", "confirm that", "i moved it", "that's right", "thats right", "i placed it"}:
        return {"action": "confirm"}

    match = re.fullmatch(r"(?:promote to )?(queen|rook|bishop|knight)", utterance)
    if match:
        return {"action": "promotion", "piece": PIECES[match.group(1)]}

    if utterance in {"why was that a mistake", "why was that mistake", "why was that bad"}:
        return {"action": "why"}

    match = re.fullmatch(r"what(?: is|'s) (white|black) threatening", utterance)
    if match:
        return {"action": "threat", "side": match.group(1)}

    if utterance in {"what happens if i take that pawn", "what if i take that pawn", "what if i take the pawn"}:
        return {"action": "what_if_pawn"}

    match = re.fullmatch(r"what(?: happens)? if i (?:play )?(.+)", utterance)
    if match:
        return {"action": "what_if", "move": match.group(1).strip()}

    return None
