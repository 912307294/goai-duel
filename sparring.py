"""人机对局：我执一方，KataGo 执另一方。

用法：
  python sparring.py init            初始化（9 路，我执黑，KataGo 执白）
  python sparring.py show            显示当前棋盘
  python sparring.py play D4         我下 D4，然后 KataGo 应一手
  python sparring.py play D4,F6      我连下两手（每手后 KataGo 各应一手）
  python sparring.py resign          我认输
  python sparring.py review          让 KataGo 复盘最近几手（下完再看，下的时候不看）
"""

from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from rules import Board, BLACK, WHITE, EMPTY, coord_to_idx, idx_to_coord, _LETTERS

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, "sparring_state.json")
KOMI = 6.5
SIZE = 9


# ---------- 状态 ----------

def load() -> dict:
    if not os.path.exists(STATE):
        return {"size": SIZE, "komi": KOMI, "moves": [], "resigned": False}
    with open(STATE, encoding="utf-8") as f:
        return json.load(f)


def save(st: dict):
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)


def rebuild(st: dict) -> Board:
    b = Board(st["size"])
    for color, coord in st["moves"]:
        c = BLACK if color == "B" else WHITE
        idx = -1 if coord == "pass" else coord_to_idx(coord, st["size"])
        b.play(idx, c)
    return b


def side_to_move(st: dict) -> int:
    return BLACK if len(st["moves"]) % 2 == 0 else WHITE


# ---------- 显示 ----------

def render(board: Board, st: dict):
    n = board.size
    marks = {}
    if st["moves"]:
        last = st["moves"][-1][1]
        if last != "pass":
            marks[coord_to_idx(last, n)] = "◉" if st["moves"][-1][0] == "B" else "◎"

    print()
    print("   " + " ".join(_LETTERS[:n]))
    for y in range(n):
        row = []
        for x in range(n):
            i = y * n + x
            v = board.grid[i]
            if i in marks:
                row.append(marks[i])
            elif v == BLACK:
                row.append("●")
            elif v == WHITE:
                row.append("○")
            else:
                ref = {(2, 2), (2, 6), (6, 2), (6, 6), (4, 4)}
                row.append("+" if (x, y) in ref else "·")
        print(f" {n - y} " + " ".join(row))
    print()
    print(f"   手数 {len(st['moves'])}   黑提 {board.captures[BLACK]}   白提 {board.captures[WHITE]}   贴目 {st['komi']}")


# ---------- KataGo ----------

def katago_move(board: Board, st: dict) -> str:
    from engine import get_katago
    core = get_katago(st["komi"])
    think = core.analyze(board, side_to_move(st), st["moves"], visits=400, komi=st["komi"])
    best = think.get("best")
    if not best:
        return "pass"
    return best["coord"]


def katago_eval(board: Board, st: dict) -> dict:
    from engine import get_katago
    core = get_katago(st["komi"])
    return core.analyze(board, side_to_move(st), st["moves"], visits=400, komi=st["komi"])


# ---------- 动作 ----------

def do_init():
    st = {"size": SIZE, "komi": KOMI, "moves": [], "resigned": False}
    save(st)
    print(f"新对局：{SIZE} 路，我执黑先行，KataGo 执白，贴目 {KOMI}")
    print(render(Board(SIZE), st) or "")


def do_show():
    st = load()
    render(rebuild(st), st)
    turn = "黑（我）" if side_to_move(st) == BLACK else "白（KataGo）"
    print(f"   轮到 {turn}")


def do_play(coords: str):
    st = load()
    if st.get("resigned"):
        print("已认输，先 init 开新局")
        return

    for raw in [c.strip().upper() for c in coords.split(",") if c.strip()]:
        if side_to_move(st) != BLACK:
            print("现在不是我的回合")
            return
        board = rebuild(st)
        idx = coord_to_idx(raw, st["size"])
        if not board.is_legal(idx, BLACK):
            print(f"✗ {raw} 不合法（已占 / 自杀 / 打劫禁着）。当前棋盘：")
            render(board, st)
            return
        board.play(idx, BLACK)
        st["moves"].append(["B", raw])
        print(f"我：{raw}")

        # KataGo 应手
        if not board.is_over():
            reply = katago_move(board, st)
            if reply.lower() == "pass":
                st["moves"].append(["W", "pass"])
                print("KataGo：停一手")
            else:
                widx = coord_to_idx(reply, st["size"])
                if board.is_legal(widx, WHITE):
                    board.play(widx, WHITE)
                    st["moves"].append(["W", reply])
                    print(f"KataGo：{reply}")
                else:
                    st["moves"].append(["W", "pass"])
                    print("KataGo：pass（返回了非法手，按停一手处理）")
        save(st)

    board = rebuild(st)
    render(board, st)
    if board.is_over():
        finish(st, board)


def finish(st: dict, board: Board):
    sc = board.area_score(st["komi"])
    if sc > 0:
        print(f"\n=== 终局：黑胜 {sc:.1f} 目 ===")
    else:
        print(f"\n=== 终局：白胜 {-sc:.1f} 目 ===")


def do_resign():
    st = load()
    st["resigned"] = True
    save(st)
    print("我认输。")
    do_review(6)


def do_review(k: int = 6):
    """复盘：让 KataGo 看最近几手里的失着。下棋时不用这个。"""
    st = load()
    if len(st["moves"]) < 2:
        print("还没下几手")
        return
    print(f"\n=== 复盘：最近 {k} 手 ===")
    for cut in range(max(0, len(st["moves"]) - k), len(st["moves"])):
        prefix = {"size": st["size"], "komi": st["komi"], "moves": st["moves"][:cut]}
        board = rebuild(prefix)
        color = BLACK if cut % 2 == 0 else WHITE
        actual = st["moves"][cut][1]
        r = katago_eval(board, prefix)
        best = r.get("best")
        wr = best["winrate"] * 100 if best else 0
        who = "我" if color == BLACK else "KataGo"
        flag = ""
        if best and actual != best["coord"] and color == BLACK:
            flag = f"  ← 建议 {best['coord']}"
        print(f"  第{cut+1}手 {who} {actual:<4} 当时胜率(行棋方) {wr:5.1f}%{flag}")


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return
    cmd = sys.argv[1]
    if cmd == "init":
        do_init()
    elif cmd == "show":
        do_show()
    elif cmd == "play":
        if len(sys.argv) < 3:
            print("用法: play D4  或  play D4,F6")
            return
        do_play(sys.argv[2])
    elif cmd == "resign":
        do_resign()
    elif cmd == "review":
        do_review(int(sys.argv[2]) if len(sys.argv) > 2 else 6)
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
