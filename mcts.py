"""自研蒙特卡洛树搜索引擎（零依赖）。

针对 19 路做了三处针对性优化，否则纯 Python 每步要几十秒：
1. 候选点裁剪：只考虑已有棋子 2 格范围 + 空盘开局模板，361 点砍到 40 个左右
2. 限深 rollout：不做完整推演到底，走 8~24 手就用静态评估截断
3. 固定时间预算：到点立刻停，保证每步耗时可预期

输出结构就是"思考过程"数据源：每个候选点的胜率、访问次数、先验、主变化序列。
"""

from __future__ import annotations

import math
import random
import time

from rules import Board, BLACK, WHITE, EMPTY, neighbors

C_PUCT = 1.9


class Node:
    __slots__ = ("move", "to_play", "prior", "visits", "value", "children", "untried")

    def __init__(self, move: int, to_play: int, prior: float = 1.0):
        self.move = move
        self.to_play = to_play
        self.prior = prior
        self.visits = 0
        self.value = 0.0      # 从 to_play 视角的平均收益
        self.children: list[Node] = []
        self.untried: list[tuple[float, int]] | None = None


def _openings(size: int) -> dict[int, float]:
    """空盘开局模板，给星位/小目一点先验，避免开局乱下。"""
    pts = {}
    if size >= 13:
        edge = 3
        far = size - 4
        for x in (edge, size // 2, far):
            for y in (edge, size // 2, far):
                pts[y * size + x] = 1.0
        # 小目
        for x, y in ((edge, far), (far, edge), (size - 4, size - 4), (3, 3)):
            pts.setdefault(y * size + x, 0.6)
    else:
        for x, y in ((2, 2), (2, size - 3), (size - 3, 2), (size - 3, size - 3),
                     (size // 2, size // 2), (2, size // 2), (size // 2, 2),
                     (size - 3, size // 2), (size // 2, size - 3)):
            pts[y * size + x] = 1.0
    return pts


def distance_map(board: Board, maxd: int = 5) -> bytearray:
    """每个交叉点到最近棋子的距离（0 表示有子）。一次 BFS 铺开，O(n)。"""
    size = board.size
    n = size * size
    grid = board.grid
    nb = neighbors(size)
    dist = bytearray([maxd + 1]) * n
    front = []
    for i in range(n):
        if grid[i]:
            dist[i] = 0
            front.append(i)
    for d in range(1, maxd + 1):
        if not front:
            break
        nxt = []
        for p in front:
            for q in nb[p]:
                if dist[q] > d:
                    dist[q] = d
                    nxt.append(q)
        front = nxt
    return dist


def candidate_moves(board: Board, radius: int = 2, color: int | None = None,
                    dist: bytearray | None = None, max_global: int = 48) -> list[int]:
    """裁剪候选点。

    必须同时包含「已有棋子近处的战术点」和「全盘的空旷大场」。
    只取局部会让 AI 被自己的第一手困在一角，永远走不出去——
    这是棋形变成一条条纹的直接原因。
    """
    size = board.size
    n = size * size
    grid = board.grid

    if grid.count(EMPTY) == n:                       # 空盘
        return [i for i in _openings(size) if grid[i] == EMPTY]

    if dist is None:
        dist = distance_map(board)

    local = []
    buckets: dict[tuple[int, int], list[int]] = {}
    for i in range(n):
        if grid[i] != EMPTY:
            continue
        d = dist[i]
        if d <= radius:
            local.append(i)
        else:
            key = (min(2, (i // size) * 3 // size), min(2, (i % size) * 3 // size))
            buckets.setdefault(key, []).append(i)

    # 大场按 3x3 分区轮流取，保证覆盖全盘而不是全挤在一侧
    picked: list[int] = []
    keys = list(buckets)
    step = 0
    while keys and len(picked) < max_global:
        k = keys[step % len(keys)]
        bucket = buckets[k]
        if bucket:
            picked.append(bucket.pop(len(bucket) // 2))
        else:
            keys.remove(k)
            continue
        step += 1

    out = local + picked
    if color is not None:
        out = [i for i in out if not board.is_true_eye(i, color)]
    return out


def nearest_stone_dist(idx: int, grid: list[int], size: int, maxd: int = 4) -> int:
    """到最近一颗棋子的距离（BFS 分层）。"""
    nb = neighbors(size)
    if grid[idx]:
        return 0
    seen = bytearray(len(grid))
    seen[idx] = 1
    ring = [idx]
    for d in range(1, maxd + 1):
        nxt = []
        for p in ring:
            for q in nb[p]:
                if seen[q]:
                    continue
                seen[q] = 1
                if grid[q]:
                    return d
                nxt.append(q)
        ring = nxt
        if not ring:
            break
    return maxd + 1


def heuristic_prior(board: Board, color: int, cands: list[int],
                    dist: bytearray | None = None) -> dict[int, float]:
    """给候选点打分：战术（打吃/逃命）优先，其次按棋理的距离偏好，再扣眼位和一线。

    距离用钟形偏好而不是简单的「越近越好」：贴死了会下成一条线，
    2~3 格的拆、跳才是围棋正常的着法间距。
    """
    size = board.size
    n = size * size
    grid = board.grid
    nb = neighbors(size)
    opp = WHITE if color == BLACK else BLACK
    out: dict[int, float] = {}

    # 棋盘分 3x3 区域统计棋子数，用来惩罚扎堆（引导 AI 分散落子）
    quad = [[0] * 3 for _ in range(3)]
    for i in range(n):
        if grid[i] != EMPTY:
            qy = min(2, (i // size) * 3 // size)
            qx = min(2, (i % size) * 3 // size)
            quad[qy][qx] += 1

    for i in cands:
        s = 0.0

        # ---- 战术分（压倒性优先） ----
        for q in nb[i]:
            v = grid[q]
            if v == opp:
                libs = board._libs_capped(q, grid, 2)
                if libs == 1:
                    s += 14.0          # 打吃：对方这块只剩一口气
                elif libs == 2:
                    s += 3.5
            elif v == color:
                libs = board._libs_capped(q, grid, 2)
                if libs == 1:
                    s += 10.0          # 救自己快被吃的子
                elif libs == 2:
                    s += 2.5

        # ---- 空间分：按到最近棋子的距离，2~3 格最符合棋理 ----
        d = dist[i] if dist is not None else nearest_stone_dist(i, grid, size, 4)
        if d == 1:
            s += 1.0
        elif d == 2:
            s += 3.0
        elif d == 3:
            s += 3.2
        elif d == 4:
            s += 2.8
        else:
            s += 2.5           # 空旷大场要能跟局部点竞争，否则永远走不出去

        # ---- 扎堆区域整体降权 ----
        qy = min(2, (i // size) * 3 // size)
        qx = min(2, (i % size) * 3 // size)
        s -= 0.3 * quad[qy][qx]

        # ---- 眼位：四邻全自己的子，下进去纯属自损 ----
        own_side = sum(1 for q in nb[i] if grid[q] == color)
        if own_side == len(nb[i]) and len(nb[i]) >= 3:
            s -= 30.0

        # ---- 边线惩罚 ----
        x, y = i % size, i // size
        edge = min(x, y, size - 1 - x, size - 1 - y)
        if edge == 0:
            s -= 9.0
            if d >= 3:
                s -= 7.0
        elif edge == 1 and d >= 3:
            s -= 3.0

        out[i] = s          # 保留负分，由调用方统一归一化，别在这里过滤掉候选
    return out


def influence_map(grid: list[int], size: int) -> list[float]:
    """棋子向四周衰减辐射，得到每个交叉点被哪方控制。

    19 路上"数子差"几乎不随落子变化，评估就分不出候选好坏；
    势力范围对落子位置敏感得多，这是纯 MCTS 在 19 路能用的关键。
    """
    n = size * size
    nb = neighbors(size)
    inf = [0.0] * n
    for i in range(n):
        v = grid[i]
        if not v:
            continue
        w = 2.4 if v == BLACK else -2.4
        inf[i] += w
        for q in nb[i]:
            inf[q] += w * 0.5
            for r in nb[q]:
                inf[r] += w * 0.18
    return inf


def evaluate(board: Board, to_play: int, komi: float) -> float:
    """静态评估：棋子 + 势力范围（地盘） - 贴目，返回 to_play 视角胜率。"""
    grid = board.grid
    size = board.size
    n = size * size
    inf = influence_map(grid, size)

    b_stones = grid.count(BLACK)
    w_stones = grid.count(WHITE)
    terr_b = 0
    terr_w = 0
    for i in range(n):
        if grid[i] == EMPTY:
            x = inf[i]
            if x > 0.9:
                terr_b += 1
            elif x < -0.9:
                terr_w += 1

    s = (b_stones + terr_b) - (w_stones + terr_w) - komi   # 黑视角目差
    if to_play == WHITE:
        s = -s
    scale = max(8.0, size * 1.15)
    return 1.0 / (1.0 + math.exp(-s / scale))


def rollout(board: Board, to_play: int, depth: int, komi: float, rng: random.Random) -> float:
    """限深随机推演，末端交给静态评估。"""
    size = board.size
    n = size * size
    color = to_play
    grid = board.grid
    nb = neighbors(size)

    for _ in range(depth):
        played = False
        tried = 0
        while tried < 8:
            # 45% 贴身落子，55% 全盘随机：保证棋局能铺开而不是全挤在一处
            if rng.random() < 0.45:
                anchor = rng.randrange(n)
                if grid[anchor] == EMPTY:
                    tried += 1
                    continue
                i = nb[anchor][rng.randrange(len(nb[anchor]))]
            else:
                i = rng.randrange(n)
            tried += 1
            # 推演里也别填自己的眼，否则盘面会被塞满、评估失去意义
            if grid[i] == EMPTY and not board.is_true_eye(i, color) and board.play(i, color):
                played = True
                break
        if not played:
            break
        color = WHITE if color == BLACK else BLACK

    return evaluate(board, to_play, komi)


class MCTS:
    """单实例搜索器。每步调用 search() 返回完整思考数据。"""

    def __init__(self, size: int = 19, komi: float = 7.5, seed: int | None = None):
        self.size = size
        self.komi = komi
        self.rng = random.Random(seed)
        self.rollout_depth = 18 if size >= 17 else 26

    def search(self, board: Board, color: int, time_budget: float = 1.5,
               max_cands: int = 18, top_n: int = 6) -> dict:
        t0 = time.monotonic()
        n = self.size * self.size
        opp = WHITE if color == BLACK else BLACK

        dist = distance_map(board)
        cands = candidate_moves(board, radius=2, color=color, dist=dist)
        prior = heuristic_prior(board, color, cands, dist)

        # 按先验排序，但必须过滤掉非法手。
        # 之前漏了这一步：被围困时先验最高的全是「贴对方子」的自杀点，
        # 结果一手都下不出去，直接 pass，然后整盘崩掉。
        items: list[tuple[int, float]] = []
        if prior:
            lo = min(prior.values())
            ranked = sorted(((k, v - lo + 0.5) for k, v in prior.items()),
                            key=lambda t: -t[1])
            checked = 0
            for idx, sc in ranked:
                checked += 1
                if board.is_legal(idx, color):
                    items.append((idx, sc))
                    if len(items) >= max_cands:
                        break
                if checked > 240:
                    break
        if not items:
            # 空盘：先验算不出分，直接用裁剪出的开局星位
            items = [(i, 1.0) for i in cands]
        if not items:
            items = [(i, 1.0) for i in range(n)
                     if board.grid[i] == EMPTY and board.is_legal(i, color)
                     and not board.is_true_eye(i, color)][:max_cands]
        if not items:
            # 剩下的空点全是自己的眼或禁着点：该停手了
            return {"candidates": [], "best": None, "sims": 0,
                    "elapsed_ms": round((time.monotonic() - t0) * 1000, 1),
                    "winrate": 0.5, "should_pass": True}

        total = sum(s for _, s in items) or 1.0
        template = [(s / total, mv) for mv, s in items]

        # 终局感知：盘中已无「有价值的点」（没有打吃、没有逃命、没有大场），
        # 且空点不多时，就别再往里填了。纯 MCTS 不懂收官价值，硬下只会把棋盘塞满。
        if prior:
            empties_cnt = board.grid.count(EMPTY)
            if empties_cnt <= self.size * 2 and max(prior.values()) < 6.0:
                return {"candidates": [], "best": None, "sims": 0,
                        "elapsed_ms": round((time.monotonic() - t0) * 1000, 1),
                        "winrate": 0.5, "should_pass": True}

        root = Node(-1, color, 1.0)
        root.untried = list(template)

        sims = 0
        while sims < 20000:
            sims += 1
            if (sims & 15) == 0 and time.monotonic() - t0 > time_budget:
                break

            sim = board.clone()
            node = root
            path = [node]

            # ---- 选择：一直往下走到有未试手的位置 ----
            while not node.untried and node.children:
                node = self._select(node)
                path.append(node)
                if not sim.play(node.move, node.to_play):
                    break

            # ---- 扩展 ----
            if node.untried:
                picked = None
                picked_prior = 0.0
                while node.untried:
                    pr, mv = node.untried.pop(0)
                    if sim.play(mv, node.to_play):
                        picked, picked_prior = mv, pr
                        break
                if picked is not None:
                    child = Node(picked, opp if node.to_play == color else color, picked_prior)
                    # 深层节点复用同一份候选模板（近似），并顺手过滤已占点
                    child.untried = [(p, mv) for p, mv in template if sim.grid[mv] == EMPTY]
                    node.children.append(child)
                    node = child
                    path.append(node)

            # ---- 评估 ----
            result = rollout(sim, node.to_play, self.rollout_depth, self.komi, self.rng)

            # ---- 回溯：路径相邻层颜色相反，收益逐层取反 ----
            v = result
            for nd in reversed(path):
                nd.visits += 1
                nd.value += v
                v = 1.0 - v

        elapsed = (time.monotonic() - t0) * 1000
        return self._report(root, board, color, elapsed, sims, top_n)

    def _select(self, node: Node) -> Node:
        sqrt_n = math.sqrt(node.visits) if node.visits else 0.0
        best = node.children[0]
        best_u = -1e18
        for c in node.children:
            q = -(c.value / c.visits) if c.visits else 0.0   # 转成当前节点行动方视角
            u = q + C_PUCT * c.prior * sqrt_n / (1 + c.visits)
            if u > best_u:
                best_u = u
                best = c
        return best

    def _report(self, root: Node, board: Board, color: int, elapsed: float,
                sims: int, top_n: int) -> dict:
        from rules import idx_to_coord
        kids = sorted(root.children, key=lambda c: -c.visits)[:top_n]
        total_v = max(1, root.visits)
        cands = []
        for c in kids:
            wr = c.value / c.visits if c.visits else 0.0
            # pv 统一从「落子方这一手」开始，跟 KataGo 的格式对齐
            pv_moves = [c.move] + self._pv(c, 7)
            cands.append({
                "idx": c.move,
                "coord": idx_to_coord(c.move, self.size),
                "visits": c.visits,
                "winrate": round(wr, 4),
                "prior": round(c.prior, 4),
                "share": round(c.visits / total_v, 3),
                "pv": [idx_to_coord(m, self.size) for m in pv_moves],
            })
        best = cands[0] if cands else None
        return {
            "candidates": cands,
            "best": best,
            "sims": sims,
            "elapsed_ms": round(elapsed, 1),
            "winrate": best["winrate"] if best else 0.5,
        }

    def _pv(self, node: Node, depth: int) -> list[int]:
        pv = []
        cur = node
        while depth > 0 and cur.children:
            cur = max(cur.children, key=lambda c: c.visits)
            if cur.visits == 0:
                break
            pv.append(cur.move)
            depth -= 1
        return pv
