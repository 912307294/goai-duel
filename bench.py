"""引擎速度与棋局合理性自检：python bench.py [size] [moves] [budget]"""

import sys, os, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from rules import Board, BLACK, WHITE, EMPTY, idx_to_coord
from mcts import MCTS, MCTS

size = int(sys.argv[1]) if len(sys.argv) > 1 else 19
nmoves = int(sys.argv[2]) if len(sys.argv) > 2 else 30
budget = float(sys.argv[3]) if len(sys.argv) > 3 else 1.0
komi = float(sys.argv[4]) if len(sys.argv) > 4 else (6.5 if size <= 13 else 7.5)

board = Board(size)
engine = MCTS(size=size, komi=komi, seed=42)
color = BLACK
total = 0.0
sims_all = 0

print(f"{size} 路，预算 {budget}s/步，贴目 {komi}，走 {nmoves} 手")
print(f"{'手':>3} {'方':<2} {'落点':<5} {'模拟':>5} {'耗时':>7}  前三候选")
for k in range(nmoves):
    r = engine.search(board, color, time_budget=budget)
    total += r["elapsed_ms"] / 1000
    sims_all += r["sims"]
    best = r["best"]
    if best is None:
        print("  无候选，停")
        break
    ok = board.play(best["idx"], color)
    top3 = "  ".join(f"{c['coord']}({c['visits']},{c['winrate']:.2f})" for c in r["candidates"][:3])
    print(f"{k+1:>3} {'黑' if color == BLACK else '白':<2} {best['coord']:<5} {r['sims']:>5} {r['elapsed_ms']:>6.0f}ms  {top3}")
    if not ok:
        print("  !! 引擎返回了非法手", best["coord"])
        break
    color = WHITE if color == BLACK else BLACK

print()
print(f"平均每步 {total/max(1,nmoves):.2f}s，平均模拟 {sims_all//max(1,nmoves)} 次")
print(f"提子 黑{board.captures[BLACK]} 白{board.captures[WHITE]}，盘面估计 {board.area_score():+.1f} 目")
print()
# 打印棋盘
for y in range(size):
    row = ""
    for x in range(size):
        v = board.grid[y * size + x]
        row += ".●○"[v] if v != EMPTY else ("+" if (x % 2 == 0 and y % 2 == 0) else ".")
    print("  " + row)
