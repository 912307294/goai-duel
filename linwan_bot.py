"""林晚的 9 路棋——基于棋理的启发式，不借用 KataGo 的判断。

训练用的"我"。核心棋理（来自 9 路专门资料，不是 19 路那套）：

1. 第一手只此天元。9 路盘小，天元一子连接四角、切断对方，是唯一的制高点。
   星位/三三在 9 路容易被压低甚至不活。
2. 死活优先于围空。9 路每一步价值极大，能吃就吃、该救就救。
3. 贴身应对。对方碰/肩，就扳；不要脱先跑去占大场。
4. 不做眼、不爬一线、不下一气自杀手。
5. 优先中央，次边，最后角——和 19 路正好相反。

每次输棋后在这里补规则。
"""

from __future__ import annotations

from rules import Board, BLACK, WHITE, EMPTY, neighbors, coord_to_idx

SIZE = 9
CENTER = 4
TENGEN = 4 * SIZE + 4        # E5


def _own_weak_blocks(board: Board, color: int) -> list[int]:
    """自己只剩 1 气的块（需要救）。"""
    n = SIZE * SIZE
    seen = bytearray(n)
    weak = []
    nb = neighbors(SIZE)
    for i in range(n):
        if board.grid[i] != color or seen[i]:
            continue
        stack = [i]
        seen[i] = 1
        group = [i]
        libs_pt = set()
        while stack:
            p = stack.pop()
            for q in nb[p]:
                v = board.grid[q]
                if v == EMPTY:
                    libs_pt.add(q)
                elif v == color and not seen[q]:
                    seen[q] = 1
                    stack.append(q)
                    group.append(q)
        if len(libs_pt) <= 1:
            weak.extend(libs_pt)
    return weak


def _nearest_stone_dist(board: Board, idx: int, maxd: int = 4) -> int:
    """到最近一颗棋子的距离。"""
    nb = neighbors(SIZE)
    if board.grid[idx]:
        return 0
    seen = bytearray(SIZE * SIZE)
    seen[idx] = 1
    ring = [idx]
    for d in range(1, maxd + 1):
        nxt = []
        for p in ring:
            for q in nb[p]:
                if seen[q]:
                    continue
                seen[q] = 1
                if board.grid[q]:
                    return d
                nxt.append(q)
        ring = nxt
        if not ring:
            break
    return maxd + 1


def move_score(board: Board, idx: int, color: int, move_no: int = 0) -> float:
    """给一手打分。分越高越想下。"""
    opp = WHITE if color == BLACK else BLACK
    nb = neighbors(SIZE)
    x, y = idx % SIZE, idx // SIZE

    # 绝对不下：自己的真眼、非法手
    if board.is_true_eye(idx, color):
        return -1e9
    if not board.is_legal(idx, color):
        return -1e9

    after = board.clone()
    before_cap = after.captures[color]
    after.play(idx, color)
    s = 0.0

    # 1. 提子（最实在的收益）
    cap = after.captures[color] - before_cap
    s += cap * 30.0 + cap * 8.0 * min(cap, 4)

    # 2. 落子后自己这块的气。只剩一气等于送死
    group, libs = after._group(idx, after.grid)
    if libs == 1:
        s -= 40.0
    elif libs == 2:
        s -= 8.0
    s += min(libs, 5) * 2.5

    # 3. 打吃对方
    for q in nb[idx]:
        if after.grid[q] == opp and after._libs_capped(q, after.grid, 2) == 1:
            s += 20.0

    # 4. 救自己只剩一气的块
    weak = set(_own_weak_blocks(board, color))
    if idx in weak:
        s += 25.0

    # 5. 大块低气：这是上一版输棋的主因——越挤越大、气越来越少，最后被一口吃掉
    gsize = len(group)
    if gsize >= 4 and libs <= 3:
        s -= 18.0
    if gsize >= 6 and libs <= 4:
        s -= 14.0
    if gsize >= 8:
        s -= 6.0 * (gsize - 7)          # 一大坨团子，基本没救了

    # 6. 连接 / 切断
    own_adj = sum(1 for q in nb[idx] if after.grid[q] == color)
    opp_adj = sum(1 for q in nb[idx] if after.grid[q] == opp)
    if own_adj >= 2:
        s += 5.0 * (own_adj - 1)
    if opp_adj >= 2:
        s += 5.0 * (opp_adj - 1)

    # 7. 空间：按到最近棋子的距离取偏好，2~3 格（拆/跳）最好。
    #    9 路的中央偏好只在前几手有效，之后必须向四周展开，否则会被围死。
    d = _nearest_stone_dist(board, idx)
    if d == 1:
        s += 1.5
    elif d in (2, 3):
        s += 3.2
    elif d == 4:
        s += 2.6
    else:
        s += 2.0

    center_weight = max(0.3, 1.0 - move_no / 30.0)
    s += (CENTER - max(abs(x - CENTER), abs(y - CENTER))) * 3.0 * center_weight

    edge = min(x, y, SIZE - 1 - x, SIZE - 1 - y)
    if edge == 0:
        s -= 14.0
    elif edge == 1:
        s -= 4.0

    # 8. 别填自己的空：四邻全是自己且不是救子
    if all(board.grid[q] == color for q in nb[idx]) and idx not in weak:
        s -= 30.0

    return s


def choose_move(board: Board, color: int, moves: list | None = None) -> int:
    """选点。开局天元，之后按打分取最高。"""
    if board.grid[TENGEN] == EMPTY and not moves:
        return TENGEN

    mn = len(moves) if moves else 0
    best, best_i = -1e18, None
    for i in range(SIZE * SIZE):
        if board.grid[i] != EMPTY:
            continue
        sc = move_score(board, i, color, mn)
        if sc > best:
            best, best_i = sc, i
    return best_i


def choose_move_search(board: Board, color: int, moves: list | None = None,
                       k: int = 8) -> int:
    """带一层对手应对的选点：挑我方前 k 个候选，估对方最强回应后取净收益最高。

    纯贪心只看自己这一手好不好，容易被对方一手全破。加这一层能明显减少
    「下完立刻被反打」的低级失误。
    """
    mn = len(moves) if moves else 0
    if board.grid[TENGEN] == EMPTY and not moves:
        return TENGEN
    opp = WHITE if color == BLACK else BLACK

    cands = []
    for i in range(SIZE * SIZE):
        if board.grid[i] != EMPTY:
            continue
        cands.append((move_score(board, i, color, mn), i))
    cands.sort(reverse=True)
    cands = cands[:k]

    best, best_val = None, -1e18
    for sc, i in cands:
        after = board.clone()
        if not after.play(i, color):
            continue
        opp_best = -1e18
        for j in range(SIZE * SIZE):
            if after.grid[j] != EMPTY:
                continue
            s2 = move_score(after, j, opp, mn + 1)
            if s2 > opp_best:
                opp_best = s2
        val = sc - 0.55 * max(0.0, opp_best)
        if val > best_val:
            best_val, best = val, i
    return best if best is not None else choose_move(board, color, moves)
    """没有正分的好点就停手。"""
    if board.grid[TENGEN] == EMPTY:
        return False
    mn = len(moves) if moves else 0
    best = -1e18
    for i in range(SIZE * SIZE):
        if board.grid[i] != EMPTY:
            continue
        sc = move_score(board, i, color, mn)
        if sc > best:
            best = sc
    return best < 0
