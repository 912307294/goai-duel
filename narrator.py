"""本地 LLM 解说：把 KataGo 的搜索数据翻成第一人称独白。

用 ollama 上的 qwen2.5:7b，模型热起来后每句约 0.4 秒，不拖对局节奏。
调用失败或超时就静默返回 None，由调用方保留模板解说兜底——宁可没解说，不能卡住对局。
"""

from __future__ import annotations

import json
import urllib.request

OLLAMA_TAGS = "http://127.0.0.1:11434/api/tags"
OLLAMA_GEN = "http://127.0.0.1:11434/api/generate"
MODEL = "qwen2.5:7b"

_enabled: bool | None = None


def available() -> bool:
    """ollama 是否在跑、模型是否存在。结果缓存，失败下次再试。"""
    global _enabled
    if _enabled is not None:
        return _enabled
    try:
        with urllib.request.urlopen(OLLAMA_TAGS, timeout=2) as r:
            data = json.load(r)
        names = [m.get("name", "") for m in data.get("models", [])]
        _enabled = any(MODEL.split(":")[0] in n for n in names)
    except Exception:
        _enabled = False
    return _enabled


def warmup():
    """预热：让模型进显存，否则第一句要等 7 秒。"""
    if not available():
        return False
    try:
        _post("你好", num_predict=8, timeout=60)
        return True
    except Exception:
        return False


def _post(prompt: str, num_predict: int = 80, timeout: float = 8.0) -> str:
    body = json.dumps({
        "model": MODEL,
        "prompt": prompt,
        "stream": False,
        "options": {
            "temperature": 0.85,
            "top_p": 0.9,
            "num_predict": num_predict,
            "repeat_penalty": 1.1,
        },
    }).encode()
    req = urllib.request.Request(
        OLLAMA_GEN, data=body,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        d = json.load(r)
    return (d.get("response") or "").strip()


def _clean(text: str) -> str:
    text = text.strip()
    # 去掉模型爱加的引号、前缀
    for pre in ("解说：", "解说:", "回答：", "我的想法：", "“", '"', "「"):
        if text.startswith(pre):
            text = text[len(pre):]
    for suf in ("”", '"', "」"):
        if text.endswith(suf):
            text = text[:-len(suf)]
    text = text.replace("\n", " ").strip()
    return text[:80]


def narrate(color: int, move_no: int, coord: str, think: dict,
            board_size: int = 19, prev_move: str | None = None,
            captures: tuple[int, int] | None = None) -> str | None:
    if not available():
        return None
    best = think.get("best")
    if not best:
        return None

    side = "黑" if color == 1 else "白"
    wr = best["winrate"] * 100
    lead = best.get("score_lead")
    second = think["candidates"][1] if len(think.get("candidates", [])) > 1 else None
    pv = (best.get("pv") or [])[:4]

    lines = [
        f"你是围棋 AI，执{side}，正在和另一个 AI 对弈。",
        f"第 {move_no} 手，你下在 {coord}。",
    ]
    if prev_move and prev_move != "pass":
        lines.append(f"对手上一手在 {prev_move}。")
    if captures:
        lines.append(f"你已提掉对方 {captures[0]} 子，被提 {captures[1]} 子。")

    lines.append(f"判断：胜率 {wr:.0f}%" + (f"，目差 {lead:+.1f} 目" if lead is not None else "") + "。")
    if second:
        gap = abs(best["winrate"] - second["winrate"]) * 100
        if gap < 2:
            lines.append(f"备选 {second['coord']} 只差 {gap:.1f} 个点，你有点犹豫。")
        else:
            lines.append(f"备选 {second['coord']} 差 {gap:.1f} 个点。")
    if len(pv) >= 2:
        lines.append("你预想的后续是 " + " ".join(pv) + "。")

    lines.append("")
    lines.append("用第一人称说一两句你此刻的想法，像棋手在心里嘀咕。")
    lines.append(f"要具体：提到哪里、想干什么（抢空、断、吃、围、逃），别只说「稳住」「再看看」这种空话。")
    lines.append(f"不要客套，不要解释规则，不要念数字。你已经下在 {coord} 了，别再说要下别处。")
    lines.append("不超过 45 字，直接输出说的话。")

    try:
        text = _post("\n".join(lines), num_predict=90, timeout=8.0)
    except Exception:
        return None
    text = _clean(text)
    return text or None
