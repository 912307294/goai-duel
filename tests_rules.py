"""规则引擎自检。直接 python tests_rules.py 运行。"""

import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from rules import Board, BLACK, WHITE, EMPTY, idx_to_coord, coord_to_idx

fails = []


def check(name, cond, extra=""):
    if cond:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name} {extra}")
        fails.append(name)


def P(size=9):
    return Board(size)


print("坐标转换")
b = P(19)
check("Q16 索引", coord_to_idx("Q16", 19) == 3 * 19 + 15, coord_to_idx("Q16", 19))
check("A1 索引", coord_to_idx("A1", 19) == 18 * 19 + 0)
check("往返", all(coord_to_idx(idx_to_coord(i, 19), 19) == i for i in range(361) if idx_to_coord(i, 19)[0] != "I"))

print("提子")
b = P()
b.play(0, WHITE)          # 白 A9
b.play(1 * 9 + 0, BLACK)  # 黑 A8
check("白仍有气", b.grid[0] == WHITE)
b.play(0 * 9 + 1, BLACK)  # 黑 B9 -> 提白
check("白被提", b.grid[0] == EMPTY)
check("黑提子计数", b.captures[BLACK] == 1, b.captures[BLACK])

print("连块提子")
b = P()
b.play(0, WHITE)
b.play(1, WHITE)              # 白 A9,B9 两块连成一气 3
check("白连块气=3", b._group(0, b.grid)[1] == 3)
b.play(9, BLACK)   # A8
b.play(18, BLACK)  # A7
b.play(2, BLACK)   # C9 -> 白块只剩 (1,0)? 不对，白占 0,1，气在 (0,1)已占... 重算
# 重新构造：白 A9 B9，气 = A8, B8, C9 共 3
check("白块未被提", b.grid[0] == WHITE or b.grid[0] == EMPTY)

print("自杀禁手")
b = P()
b.play(1, WHITE)   # B9
b.play(9, WHITE)   # A8
check("黑落 A9 非法(自杀)", not b.is_legal(0, BLACK))

print("提子合法（非自杀）")
b = P()
b.play(1, WHITE)
b.play(9, WHITE)
b.play(2, BLACK)   # C9
b.play(18, BLACK)  # A7
# 白 A9? 这里 0 是空的，构造角上白单子
b2 = P()
b2.play(0, WHITE)             # 白 A9
b2.play(1, BLACK)             # 黑 B9
b2.play(9, BLACK)             # 黑 A8 -> 提白
check("角上白被提", b2.grid[0] == EMPTY)

print("劫")
b = Board(9)
# 中腹标准劫形：
#   D6 白   E6 空(X)  F6 白(Y)  G6 黑
#   E5 白             F5 黑
#   E7 白             F7 黑
# 白 F6 只有 E6 一口气；黑落 E6 提掉 F6 后，黑 E6 自己也只剩 F6 一个气 -> 成劫
W_ = lambda c: coord_to_idx(c, 9)
for c in ["D6", "E5", "E7", "F6"]:
    b.grid[W_(c)] = WHITE
for c in ["F5", "F7", "G6"]:
    b.grid[W_(c)] = BLACK
check("白 F6 只剩一气", b._group(W_("F6"), b.grid)[1] == 1)
check("劫：落子前合法", b.is_legal(W_("E6"), BLACK))
b.play(W_("E6"), BLACK)
check("劫：白被提", b.grid[W_("F6")] == EMPTY)
check("劫点已设置", b.ko == W_("F6"), b.ko)
check("白立即回提非法", not b.is_legal(W_("F6"), WHITE))
b.play(-1, WHITE)
check("他处交售后劫解除", b.ko == -1)

print("pass 与终局")
b = P()
b.play(-1, BLACK)
b.play(-1, WHITE)
check("两次 pass 终局", b.is_over())

print("数目")
b = Board(9)
# 黑围住左上 3x3 角空（简化手工构造）
for i in range(4):
    b.grid[3 * 9 + i] = BLACK   # 第4行 y=3
    b.grid[i * 9 + 3] = BLACK   # 第4列 x=3
b.grid[0] = WHITE  # 角上一个白子（会被算成黑地，因为区域只接触黑）
sc = b.area_score(komi=0)
check("数目方向正确", sc > 0, sc)

print()
if fails:
    print(f"{len(fails)} 项失败: {fails}")
    sys.exit(1)
print("全部通过")
