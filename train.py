"""训练：林晚 bot vs KataGo，阶梯提升强度。

用法：
  python train.py 10 6        # KataGo 10 visits，打 6 盘
  python train.py 20 6
  python train.py 50 4
"""

from __future__ import annotations

import json
import os
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from rules import Board, BLACK, WHITE, EMPTY, coord_to_idx, idx_to_coord
import linwan_bot
from engine import get_katago

KOMI = 6.5
SIZE = 9
OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "games")


def save_and_push(moves_list: list, meta: dict, port: int = 8770) -> bool:
    """存盘，并推到网页上让这一局可直接看。"""
    os.makedirs(OUT_DIR, exist_ok=True)
    path = os.path.join(OUT_DIR, f"{meta['tag']}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"moves": moves_list, **meta}, f, ensure_ascii=False, indent=1)
    try:
        body = json.dumps({"moves": moves_list, "size": SIZE}).encode()
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/load_moves",
            data=body, headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=10).read()
        return True
    except Exception:
        return False


def play_one(kata_visits: int, bot_color: int = BLACK, max_moves: int = 120,
             verbose: bool = False):
    board = Board(SIZE)
    moves: list[list] = []
    core = get_katago(KOMI)
    color = BLACK
    passes = 0
    captured_by_bot = 0

    while len(moves) < max_moves:
        if board.is_over():
            break
        if color == bot_color:
            idx = linwan_bot.choose_move_search(board, color, moves)
            if idx is None:
                board.play(-1, color)
                moves.append(["B" if color == BLACK else "W", "pass"])
                color = WHITE if color == BLACK else BLACK
                continue
        else:
            ev = core.analyze(board, color, moves, visits=kata_visits, komi=KOMI)
            best = ev.get("best")
            if not best:
                board.play(-1, color)
                moves.append(["B" if color == BLACK else "W", "pass"])
                color = WHITE if color == BLACK else BLACK
                continue
            idx = coord_to_idx(best["coord"], SIZE)

        if not board.play(idx, color):
            # 兜底：找个合法点（不该发生）
            for j in range(SIZE * SIZE):
                if board.play(j, color):
                    idx = j
                    break
            else:
                board.play(-1, color)
        # 注意：KataGo 的 moves 必须是 "B"/"W" 字符串，传整数会让它忽略整段历史
        moves.append(["B" if color == BLACK else "W", idx_to_coord(idx, SIZE)])
        color = WHITE if color == BLACK else BLACK

    score = board.area_score(KOMI)          # 正=黑好
    bot_won = score > 0 if bot_color == BLACK else score < 0
    margin = abs(score)
    return {"won": bot_won, "score": score, "margin": margin,
            "moves": len(moves), "board": board, "moves_list": moves}


def main():
    kata_visits = int(sys.argv[1]) if len(sys.argv) > 1 else 10
    games = int(sys.argv[2]) if len(sys.argv) > 2 else 6

    print(f"KataGo {kata_visits} visits vs 林晚 bot（9 路，贴目 {KOMI}）")
    print(f"{'局':>3} {'结果':>4} {'目差':>7} {'手数':>4}  网页")
    wins = 0
    for g in range(games):
        bot_color = BLACK if g % 2 == 0 else WHITE
        r = play_one(kata_visits, bot_color)
        wins += 1 if r["won"] else 0
        tag = "执黑" if bot_color == BLACK else "执白"
        meta = {
            "tag": f"v{kata_visits}_g{g+1}_{'win' if r['won'] else 'lose'}",
            "kata_visits": kata_visits,
            "bot_color": "B" if bot_color == BLACK else "W",
            "won": r["won"],
            "score": round(r["score"], 1),
        }
        pushed = save_and_push(r["moves_list"], meta)
        print(f"{g+1:>3} {tag}{'胜' if r['won'] else '负':>2} "
              f"{r['score']:>+7.1f} {r['moves']:>4}  {'已推送' if pushed else '未推送'}")
    print(f"\n战绩 {wins}/{games}")


if __name__ == "__main__":
    main()
