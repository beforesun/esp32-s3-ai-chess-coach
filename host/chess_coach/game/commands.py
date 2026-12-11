"""Local voice commands. These run before any language model."""

from __future__ import annotations

import re

DIFFICULTIES = ("beginner", "easy", "medium", "hard")
PIECES = {"queen": "q", "rook": "r", "bishop": "b", "knight": "n"}
ZH_DIFFICULTIES = {
    "新手": "beginner",
    "入门": "beginner",
    "初级": "beginner",
    "简单": "easy",
    "中等": "medium",
    "普通": "medium",
    "中级": "medium",
    "困难": "hard",
    "高手": "hard",
    "大师": "hard",
}
ZH_PIECES = {
    "后": "q",
    "皇后": "q",
    "王后": "q",
    "车": "r",
    "战车": "r",
    "城堡": "r",
    "象": "b",
    "主教": "b",
    "马": "n",
    "骑士": "n",
}


def normalize(text: str) -> str:
    cleaned = text.strip().lower()
    cleaned = cleaned.replace("’", "'")
    cleaned = re.sub(r"[.!?。！？，,]+$", "", cleaned).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned


def parse_command(text: str) -> dict | None:
    utterance = normalize(text)
    if not utterance:
        return None
    compact = utterance.replace(" ", "")

    # --- Chinese voice commands ---
    zh_diff = re.fullmatch(
        r"(?:请)?(?:把)?(?:难度)?(?:设为|调成|调到|改为|切换为|切换到|切换|选)?(新手|入门|初级|简单|中等|普通|中级|困难|高手|大师)(?:难度|模式)?",
        compact,
    )
    if zh_diff:
        return {"action": "difficulty", "difficulty": ZH_DIFFICULTIES[zh_diff.group(1)]}

    if compact in {"教练模式", "切换到教练模式", "切换教练模式", "开启教练模式", "指导模式"}:
        return {"action": "mode", "mode": "coach"}
    if compact in {"对弈模式", "对手模式", "切换到对弈模式", "切换对弈模式", "普通对弈"}:
        return {"action": "mode", "mode": "opponent"}

    if compact in {"提示", "给个提示", "给我提示", "给点提示", "怎么走", "帮帮我"}:
        return {"action": "hint"}

    if compact in {"再说一遍", "重复一遍", "重复走法", "没听清", "重说一遍", "刚才说什么"}:
        return {"action": "repeat"}

    if compact in {"悔两步", "悔一回合", "撤回两步", "撤回一回合", "悔棋两步"}:
        return {"action": "takeback", "plies": 2}
    if compact in {"悔棋", "悔一步", "撤回", "退一步", "重走"}:
        return {"action": "takeback", "plies": 1}

    if compact in {"检查棋盘", "检查走子", "看棋盘", "看下棋盘", "识别棋盘"}:
        return {"action": "check"}

    if compact in {"确认", "确认走子", "走好了", "摆好了", "放好了", "对了", "好的", "没问题"}:
        return {"action": "confirm"}

    zh_promo = re.fullmatch(r"(?:升变|变成|变|选|要)(后|皇后|王后|车|战车|城堡|象|主教|马|骑士)", compact)
    if zh_promo:
        return {"action": "promotion", "piece": ZH_PIECES[zh_promo.group(1)]}

    if compact in {"为什么这步不好", "为什么错了", "为什么不好", "为什么是漏招", "错在哪", "哪里不好"}:
        return {"action": "why"}

    zh_threat = re.fullmatch(r"(白方|白棋|黑方|黑棋|对方)(?:在)?威胁什么(?:呢)?", compact)
    if zh_threat:
        token = zh_threat.group(1)
        side = "white" if "白" in token else ("black" if "黑" in token else "black")
        return {"action": "threat", "side": side}

    if compact in {"如果我吃那个兵会怎样", "吃那个兵会怎样", "如果吃兵会怎样"}:
        return {"action": "what_if_pawn"}

    zh_what_if = re.fullmatch(r"(?:如果|要是)(?:我)?(?:走|下)(.+?)(?:会怎样|怎么样|行不行|好不好)?", compact)
    if zh_what_if:
        return {"action": "what_if", "move": zh_what_if.group(1).strip()}

    # --- English voice commands ---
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
