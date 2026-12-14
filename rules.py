"""围棋规则引擎（零依赖，纯标准库）。

提供：提子、自杀禁手、简单劫、数目、合法着点枚举。
棋盘用扁平数组表示，idx = y * size + x。
"""

from __future__ import annotations

EMPTY = 0
BLACK = 1
WHITE = 2

_OPP = {BLACK: WHITE, WHITE: BLACK}
COLOR_NAME = {BLACK: "黑", WHITE: "白"}

# 围棋坐标跳过的字母
_LETTERS = "ABCDEFGHJKLMNOPQRSTUVWXYZ"

_NEIGHBORS: dict[int, list[list[int]]] = {}


def neighbors(size: int) -> list[list[int]]:
    """返回每个交叉点的邻居索引表（按棋盘尺寸缓存）。"""
    tbl = _NEIGHBORS.get(size)
    if tbl is None:
        tbl = [[] for _ in range(size * size)]
        for y in range(size):
            for x in range(size):
                i = y * size + x
                if x > 0:
                    tbl[i].append(i - 1)
                if x < size - 1:
                    tbl[i].append(i + 1)
                if y > 0:
                    tbl[i].append(i - size)
                if y < size - 1:
                    tbl[i].append(i + size)
        _NEIGHBORS[size] = tbl
    return tbl


def idx_to_coord(idx: int, size: int) -> str:
    """索引 -> GTP 风格坐标，如 Q16（左下为 A1）。"""
    if idx < 0:
        return "pass"
    x = idx % size
    y = idx // size
    return f"{_LETTERS[x]}{size - y}"


def coord_to_idx(coord: str, size: int) -> int:
    if coord.lower() == "pass":
        return -1
    coord = coord.strip().upper()
    x = _LETTERS.index(coord[0])
    y = size - int(coord[1:])
    return y * size + x


class Board:
    """一个可变的围棋棋盘。clone() 用于搜索树里分叉。"""

    __slots__ = ("size", "grid", "ko", "captures", "passes", "move_num")

    def __init__(self, size: int = 19):
        self.size = size
        self.grid = [EMPTY] * (size * size)
        self.ko = -1           # 劫点索引，-1 表示无劫
        self.captures = [0, 0, 0]  # captures[BLACK] = 黑方提掉的白子数
        self.passes = 0        # 连续 pass 次数
        self.move_num = 0

    # ---------- 基础查询 ----------

    def clone(self) -> "Board":
        b = Board.__new__(Board)
        b.size = self.size
        b.grid = self.grid.copy()
        b.ko = self.ko
        b.captures = self.captures.copy()
        b.passes = self.passes
        b.move_num = self.move_num
        return b

    def _group(self, idx: int, grid: list[int]) -> tuple[list[int], int]:
        """返回 (连通块点列表, 气数)。用 bytearray 做标记，比 set 快一倍多。"""
        nb = neighbors(self.size)
        n = len(grid)
        color = grid[idx]
        mark = bytearray(n)
        mark[idx] = 1
        lib_seen = bytearray(n)
        stack = [idx]
        group = [idx]
        libs = 0
        while stack:
            p = stack.pop()
            for q in nb[p]:
                v = grid[q]
                if v == EMPTY:
                    if not lib_seen[q]:
                        lib_seen[q] = 1
                        libs += 1
                elif v == color and not mark[q]:
                    mark[q] = 1
                    stack.append(q)
                    group.append(q)
        return group, libs

    def _libs_capped(self, idx: int, grid: list[int], cap: int = 2) -> int:
        """数气，但数到 cap 就返回。提子判定只需要知道「是否 0」或「是否 1」。"""
        nb = neighbors(self.size)
        n = len(grid)
        color = grid[idx]
        mark = bytearray(n)
        mark[idx] = 1
        lib_seen = bytearray(n)
        stack = [idx]
        libs = 0
        while stack:
            p = stack.pop()
            for q in nb[p]:
                v = grid[q]
                if v == EMPTY:
                    if not lib_seen[q]:
                        lib_seen[q] = 1
                        libs += 1
                        if libs >= cap:
                            return libs
                elif v == color and not mark[q]:
                    mark[q] = 1
                    stack.append(q)
        return libs

    def is_legal(self, idx: int, color: int) -> bool:
        """判断落子是否合法（不含 pass）。"""
        if idx < 0 or idx >= self.size * self.size:
            return False
        if self.grid[idx] != EMPTY:
            return False
        if idx == self.ko:
            return False
        opp = _OPP[color]
        nb = neighbors(self.size)
        grid = self.grid
        # 先看是否有提子可能
        captured = 0
        for q in nb[idx]:
            if grid[q] == opp:
                if self._libs_capped(q, grid, 2) == 1:   # 只剩 idx 这一口气
                    captured = 1
                    break
        if captured:
            return True
        # 无提子，检查自杀：落子后自己块必须有气
        grid[idx] = color
        ok = self._libs_capped(idx, grid, 1) > 0
        grid[idx] = EMPTY
        return ok

    # ---------- 落子 ----------

    def play(self, idx: int, color: int) -> bool:
        """落子。idx=-1 表示 pass。返回是否成功。"""
        if idx < 0:
            self.ko = -1
            self.passes += 1
            self.move_num += 1
            return True

        n = self.size * self.size
        if idx >= n or self.grid[idx] != EMPTY or idx == self.ko:
            return False

        opp = _OPP[color]
        nb = neighbors(self.size)
        grid = self.grid
        grid[idx] = color

        removed: list[int] = []
        captured_idx = -1
        for q in nb[idx]:
            if grid[q] == opp and self._libs_capped(q, grid, 1) == 0:
                group, _ = self._group(q, grid)
                for p in group:
                    grid[p] = EMPTY
                    removed.append(p)
                if len(group) == 1:
                    captured_idx = group[0]

        # 自杀检查（只需知道有没有气）
        if self._libs_capped(idx, grid, 1) == 0:
            for p in removed:
                grid[p] = opp
            grid[idx] = EMPTY
            return False

        # 劫判定：提掉对方一子，且自己落子形成的块只有一子一口气
        self.ko = -1
        if captured_idx >= 0:
            g2, libs2 = self._group(idx, grid)
            if len(g2) == 1 and libs2 == 1:
                self.ko = captured_idx

        self.captures[color] += len(removed)
        self.passes = 0
        self.move_num += 1
        return True

    def is_true_eye(self, idx: int, color: int) -> bool:
        """该点是否是自己不可填的眼位：空点且四邻全是自己的子。

        下进去等于自减一目，还给了对方利用的机会。纯 MCTS 的评估里
        「子数 +1、地 -1」净变化为零，所以必须显式禁掉，否则它会一直填眼。
        """
        if self.grid[idx] != EMPTY:
            return False
        grid = self.grid
        for q in neighbors(self.size)[idx]:
            if grid[q] != color:
                return False
        return True

    def has_liberty_after(self, idx: int, color: int) -> bool:
        """假设在 idx 落子后，己方块是否还有气（不含提子的简化判断）。"""
        return self._libs_capped(idx, self.grid, 1) > 0

    def legal_moves(self, color: int) -> list[int]:
        n = self.size * self.size
        return [i for i in range(n) if self.is_legal(i, color)]

    # ---------- 终局与胜负 ----------

    def is_over(self) -> bool:
        return self.passes >= 2

    def area_score(self, komi: float = 7.5) -> float:
        """中国规则数子：棋子 + 单方围住的空点。返回黑方优势（正=黑好）。"""
        n = self.size * self.size
        nb = neighbors(self.size)
        grid = self.grid
        black = 0
        white = 0
        seen = [False] * n
        for i in range(n):
            c = grid[i]
            if c == BLACK:
                black += 1
            elif c == WHITE:
                white += 1
            elif not seen[i]:
                region = 0
                stack = [i]
                seen[i] = True
                touch_b = touch_w = False
                while stack:
                    p = stack.pop()
                    region += 1
                    for q in nb[p]:
                        v = grid[q]
                        if v == EMPTY:
                            if not seen[q]:
                                seen[q] = True
                                stack.append(q)
                        elif v == BLACK:
                            touch_b = True
                        else:
                            touch_w = True
                if touch_b and not touch_w:
                    black += region
                elif touch_w and not touch_b:
                    white += region
        return black - white - komi

    def quick_score(self, komi: float = 7.5) -> float:
        """轻量评估，供搜索内部快速判优劣（不做死活判定）。"""
        grid = self.grid
        b = grid.count(BLACK) + self.captures[BLACK]
        w = grid.count(WHITE) + self.captures[WHITE] + komi
        return b - w

    def snapshot(self) -> list[int]:
        return self.grid.copy()

    def to_dict(self) -> dict:
        return {
            "size": self.size,
            "grid": self.grid,
            "ko": self.ko,
            "captures": {"black": self.captures[BLACK], "white": self.captures[WHITE]},
            "passes": self.passes,
            "move_num": self.move_num,
        }
