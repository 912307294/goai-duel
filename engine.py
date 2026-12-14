"""对局调度：两个引擎轮流下棋，把每一步的思考数据推给前端。

引擎通过 analyze() 统一接口接入，MCTS 是当前实现，
M3 阶段再挂 KataGo，上层调度不用改。
"""

from __future__ import annotations

import os
import queue
import threading
import time

from rules import Board, BLACK, WHITE, EMPTY, coord_to_idx, idx_to_coord
from mcts import MCTS

KATAGO_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "engines", "katago")

# 同一套 KataGo，换权重就是一个不同的「模型」：网络越大越强，也越吃显存
KATAGO_MODELS = {
    "b18": ("b18c384", os.path.join(KATAGO_DIR, "kata1-b18c384nbt.bin.gz")),
    "b28": ("b28c512", os.path.join(KATAGO_DIR, "pkg", "Library", "var", "weights",
                                    "kata1-b28c512nbt-s8209287936-d4596492266.bin.gz")),
}

# 加载一次模型要几秒，按网络分别常驻，别每次重开
_KATAGO_CORES: dict = {}


def get_katago(komi: float = 7.5, model: str = "b18"):
    key = model if model in KATAGO_MODELS else "b18"
    core = _KATAGO_CORES.get(key)
    if core is None:
        from katago_engine import KataGoEngine
        _name, path = KATAGO_MODELS[key]
        if not os.path.exists(path):
            raise RuntimeError(f"找不到 KataGo 权重 {path}")
        core = KataGoEngine("KataGo", 800, KATAGO_DIR, komi, model_path=path)
        core.start(wait_ready=True)
        _KATAGO_CORES[key] = core
    return core


def eval_with_katago(board, color: int, moves: list, komi: float,
                     model: str = "b18", visits: int = 60):
    """借 KataGo 快速评估一个已经落完子的局面。

    GNU Go / 林晚 bot 自己不算胜率，前端又需要胜率曲线和地盘热力图，
    所以统一用 KataGo 客观评估，落子的是谁不影响这些数字的真实性。
    返回 (该方视角胜率, 该方视角目差, ownership)。
    """
    core = get_katago(komi, model)
    after = board.clone()
    mv = list(moves or [])
    nxt = WHITE if color == BLACK else BLACK
    ev = core.analyze(after, nxt, mv, visits=visits, komi=komi)
    black_wr = ev["winrate"] if nxt == BLACK else 1.0 - ev["winrate"]
    wr = black_wr if color == BLACK else 1.0 - black_wr
    # scoreLead / winrate 都是「轮到的那一方」视角，而轮到的是对手，
    # 所以落到 color 视角要取反（之前这里按 color 判断，黑方符号是反的）
    lead = -(ev.get("score_lead") or 0.0)
    return wr, lead, ev.get("ownership")


class MCTSEngine:
    """自研 MCTS 引擎包装。"""

    kind = "mcts"

    def __init__(self, name: str, time_budget: float, seed: int | None = None,
                 size: int = 19, komi: float = 7.5):
        self.name = name
        self.time_budget = time_budget
        self.size = size
        self.komi = komi
        self.core = MCTS(size=size, komi=komi, seed=seed)

    def set_komi(self, komi: float):
        self.komi = komi
        self.core.komi = komi

    def analyze(self, board: Board, color: int, moves: list | None = None) -> dict:
        return self.core.search(board, color, time_budget=self.time_budget)

    @property
    def label(self) -> str:
        return f"{self.name} · {self.time_budget:.1f}s/步"


def build_narration(color: int, think: dict, board: Board, komi: float) -> str:
    """把搜索数据翻成一句人话。M4 阶段换成 LLM，这里先用模板。"""
    best = think.get("best")
    side = "黑" if color == BLACK else "白"
    if not best:
        return f"{side}棋没有找到合法的着点，只能停一手。"

    coord = best["coord"]
    wr = best["winrate"] * 100
    visits = think.get("sims") or best["visits"]
    second = think["candidates"][1] if len(think["candidates"]) > 1 else None

    # 局面判断
    if wr > 65:
        mood = "局面我占优"
    elif wr > 55:
        mood = "我稍微好一点"
    elif wr > 45:
        mood = "基本均势"
    elif wr > 35:
        mood = "我有点吃力"
    else:
        mood = "形势不太妙"

    parts = [f"{mood}，胜率 {wr:.0f}%。"]

    # 这一手的性质
    idx = best["idx"]
    from rules import neighbors
    nb = neighbors(board.size)
    opp = WHITE if color == BLACK else BLACK
    atari_opp = False
    save_self = False
    for q in nb[idx]:
        if board.grid[q] == opp:
            g, libs = board._group(q, board.grid)
            if libs == 1:
                atari_opp = True
        elif board.grid[q] == color:
            g, libs = board._group(q, board.grid)
            if libs == 1:
                save_self = True

    if atari_opp:
        parts.append(f"下在 {coord} 打吃，对方这块只剩一口气了。")
    elif save_self:
        parts.append(f"{coord} 是为了接应自己快被吃的子。")
    elif second and best["share"] > 0.6:
        parts.append(f"{coord} 是这一带最顺手的一手，我在 {visits} 次推演里反复回到这里。")
    else:
        parts.append(f"选 {coord}，{visits} 次推演后它的期望最高。")

    # 候选差距
    if second:
        gap = (best["winrate"] - second["winrate"]) * 100
        if abs(gap) < 0.5:
            parts.append(f"其实 {second['coord']} 也差不多，几乎持平。")
        elif abs(gap) < 1.5:
            parts.append(f"{second['coord']} 也只差 {abs(gap):.1f} 个点，我有点犹豫。")
        elif gap < 0:
            parts.append(f"不过 {second['coord']} 的胜率反而高了 {-gap:.1f} 个点，这一手我没把握。")
        elif gap > 6:
            parts.append(f"比备选的 {second['coord']} 高了 {gap:.1f} 个点，这个选择比较明确。")

    # 主变化
    pv = best.get("pv") or []
    if len(pv) >= 2:
        parts.append("我预想的后续是 " + " → ".join(pv[:4]) + "。")

    return "".join(parts)


class _EvalMixin:
    """给「自己不算胜率」的引擎补上客观评估，让曲线的数字仍然真实。"""

    komi: float
    eval_model = "b18"

    def _finish_think(self, board, color: int, idx, moves: list, t0: float,
                      extra: dict | None = None) -> dict:
        after = board.clone()
        play_idx = idx
        if play_idx is not None and not after.play(play_idx, color):
            play_idx = None
        coord = idx_to_coord(play_idx, board.size) if play_idx is not None else "pass"
        mv = list(moves or []) + [["B" if color == BLACK else "W", coord]]
        try:
            wr, lead, ownership = eval_with_katago(after, color, mv, self.komi,
                                                   model=self.eval_model)
        except Exception:
            wr, lead, ownership = 0.5, 0.0, None
        out = {
            "best": {"coord": coord, "idx": play_idx if play_idx is not None else -1,
                     "winrate": wr, "score_lead": lead, "visits": 0,
                     "prior": 0.0, "share": 0.0, "pv": []},
            "candidates": [],
            "sims": 0,
            "elapsed_ms": round((time.monotonic() - t0) * 1000, 1),
            "winrate": wr,
            "ownership": ownership,
        }
        if extra:
            out.update(extra)
        return out


class LinwanBotPlayer(_EvalMixin):
    """我的 9 路启发式 bot。落子后借 KataGo 快速评估，保证曲线是真实数据。"""

    def __init__(self, name: str = "林晚 bot", komi: float = 6.5):
        self.name = name
        self.visits = 0
        self.komi = komi

    @property
    def label(self) -> str:
        return f"{self.name} · 启发式"

    def analyze(self, board, color: int, moves: list | None = None) -> dict:
        import linwan_bot
        t0 = time.monotonic()
        idx = linwan_bot.choose_move_search(board, color, moves)
        return self._finish_think(board, color, idx, moves or [], t0)


class GNUGoPlayer(_EvalMixin):
    """GNU Go 3.8（WASM）。

    走的是模式匹配 + 局部死活搜索，跟 KataGo 的神经网络是两条路。
    它不输出候选和 PV，也不给胜率——所以胜率/地盘统一由 KataGo 事后评估。
    """

    eval_model = "b18"

    def __init__(self, name: str = "GNU Go 3.8", komi: float = 6.5):
        self.name = name
        self.visits = 0
        self.komi = komi
        self.last_error = ""

    @property
    def label(self) -> str:
        return f"{self.name} · 模式匹配 + 死活搜索"

    def analyze(self, board, color: int, moves: list | None = None) -> dict:
        from gnugo_engine import get_gnugo
        t0 = time.monotonic()
        idx = None
        try:
            r = get_gnugo().genmove(board.size, self.komi, moves or [])
            if not r.get("ok"):
                raise RuntimeError(r.get("error") or "未知错误")
            mv = (r.get("move") or "pass").lower()
            if mv != "pass":
                cand = coord_to_idx(mv.upper(), board.size)
                if cand >= 0 and board.is_legal(cand, color):
                    idx = cand
        except Exception as e:
            self.last_error = str(e)
        return self._finish_think(board, color, idx, moves or [], t0,
                                  {"engine_note": "GNU Go 不提供搜索统计，胜率由 KataGo 评估"})


class SayuriPlayer(_EvalMixin):
    """Sayuri v0.10.0：AlphaZero 路线（Gumbel 搜索 + 乐观策略），带 b12x384 权重。

    和 KataGo 同为神经网络引擎，但训练方式、搜索算法、棋风都不同，
    是这几家里唯一能在棋力上跟 KataGo 摆在一起看的东西。
    """

    eval_model = "b18"

    def __init__(self, name: str = "Sayuri", komi: float = 6.5,
                 playouts: int = 400, threads: int = 2):
        self.name = name
        self.komi = komi
        self.visits = playouts
        self.threads = threads
        self.core = None

    @property
    def label(self) -> str:
        return f"{self.name} · {self.visits} playouts"

    def _engine(self):
        if self.core is None:
            from gtp_engine import SayuriEngine
            base = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "engines", "sayuri")
            self.core = SayuriEngine(base, playouts=self.visits, threads=self.threads)
            self.core.start()
        return self.core

    def analyze(self, board, color: int, moves: list | None = None) -> dict:
        t0 = time.monotonic()
        idx = None
        try:
            core = self._engine()
            mv = core.genmove("B" if color == BLACK else "W",
                              board.size, self.komi, moves or [])
            mv = (mv or "").strip()
            if mv and mv.lower() != "pass":
                cand = coord_to_idx(mv.upper(), board.size)
                if cand >= 0 and board.is_legal(cand, color):
                    idx = cand
        except Exception as e:
            self.last_error = str(e)
        return self._finish_think(board, color, idx, moves or [], t0,
                                  {"engine_note": "Sayuri 不输出候选与 PV，胜率由 KataGo 评估"})


# 可选的「棋手」，网页上能自由给黑白各挑一个
GROUP_KATAGO = "KataGo（神经网络）"
GROUP_OTHER = "其他开源引擎"
GROUP_SELF = "自研 / 手动"

ENGINE_GROUPS = [GROUP_KATAGO, GROUP_OTHER, GROUP_SELF]

ENGINE_SPECS = {
    "katago_b28_400": {
        "label": "KataGo b28c512 (400v)", "group": GROUP_KATAGO,
        "kind": "katago", "model": "b28", "visits": 400,
        "desc": "最大的网络，259MB。同 visits 下比 b18 更准，显存吃得更多",
    },
    "katago_1200": {
        "label": "KataGo b18c384 (1200v)", "group": GROUP_KATAGO,
        "kind": "katago", "model": "b18", "visits": 1200,
        "desc": "当前主力，约 1.7 秒/步，业余强段水平",
    },
    "katago_400": {
        "label": "KataGo b18c384 (400v)", "group": GROUP_KATAGO,
        "kind": "katago", "model": "b18", "visits": 400,
        "desc": "默认强度，约 0.5~0.8 秒/步",
    },
    "katago_100": {
        "label": "KataGo b18c384 (100v)", "group": GROUP_KATAGO,
        "kind": "katago", "model": "b18", "visits": 100,
        "desc": "快棋，适合练手",
    },
    "katago_20": {
        "label": "KataGo b18c384 (20v)", "group": GROUP_KATAGO,
        "kind": "katago", "model": "b18", "visits": 20,
        "desc": "极弱，接近入门水平",
    },
    "gnugo": {
        "label": "GNU Go 3.8", "group": GROUP_OTHER,
        "kind": "gnugo", "visits": 0,
        "desc": "1989 年起的经典引擎，模式匹配+局部死活搜索，WASM 版，不用 GPU",
    },
    "sayuri": {
        "label": "Sayuri v0.10.0 (400 playouts)", "group": GROUP_OTHER,
        "kind": "sayuri", "visits": 400,
        "desc": "AlphaZero 路线，Gumbel 搜索 + 乐观策略，72MB 权重，CUDA 跑每步 0.1~1.4 秒",
    },
    "sayuri_1200": {
        "label": "Sayuri v0.10.0 (1200 playouts)", "group": GROUP_OTHER,
        "kind": "sayuri", "visits": 1200,
        "desc": "同网络三倍算力，每步约 0.5~4 秒",
    },
    "sayuri_4000": {
        "label": "Sayuri v0.10.0 (4000 playouts)", "group": GROUP_OTHER,
        "kind": "sayuri", "visits": 4000,
        "desc": "同网络十倍算力，每步约 2~14 秒。用来验证「加算力能不能顶住 KataGo」",
    },
    "linwan": {
        "label": "林晚 bot（启发式）", "group": GROUP_SELF,
        "kind": "linwan", "visits": 0,
        "desc": "我手写的 9 路启发式，约等于 KataGo 2~3 visits",
    },
    "mcts": {
        "label": "自研 MCTS（纯 Python）", "group": GROUP_SELF,
        "kind": "mcts", "visits": 0,
        "desc": "无神经网络，靠随机推演，19 路区分度低",
    },
    "human": {
        "label": "我手动落子", "group": GROUP_SELF,
        "kind": "human", "visits": 0,
        "desc": "等我通过接口提交每一手",
    },
}


def make_player(spec_key: str, match, komi: float, size: int):
    spec = ENGINE_SPECS.get(spec_key) or ENGINE_SPECS["katago_400"]
    kind = spec["kind"]
    if kind == "human":
        return HumanPlayer(match, "林晚")
    if kind == "linwan":
        return LinwanBotPlayer("林晚 bot", komi)
    if kind == "gnugo":
        return GNUGoPlayer("GNU Go 3.8", komi)
    if kind == "sayuri":
        return SayuriPlayer("Sayuri", komi, playouts=spec.get("visits", 400), threads=2)
    if kind == "mcts":
        return MCTSEngine("自研 MCTS", 1.2, size=size, komi=komi)
    from katago_engine import KataGoPlayer
    model = spec.get("model", "b18")
    core = get_katago(komi, model)
    tag = KATAGO_MODELS.get(model, ("b18c384", ""))[0]
    return KataGoPlayer(core, f"KataGo {tag}", spec["visits"], komi)


class HumanPlayer:
    """外部控制的一方：阻塞等待 /api/human_move 送来落子。

    用于「我 vs KataGo」：我通过 HTTP 提交每一手，网页实时显示。
    """

    def __init__(self, match, name: str = "林晚"):
        self.match = match
        self.name = name
        self.visits = 0

    @property
    def label(self) -> str:
        return f"{self.name} · 由我落子"

    def analyze(self, board, color: int, moves: list | None = None) -> dict:
        return self.match.wait_human(board, color)


class Match:
    """一盘对局。后台线程驱动，事件通过 queue 推给所有订阅者。"""

    def __init__(self, size: int = 19, komi: float | None = None,
                 black_budget: float = 1.5, white_budget: float = 0.9,
                 engine_kind: str = "katago", black_visits: int = 1200,
                 white_visits: int = 400, use_llm: bool = False,
                 human_color: int | None = None,
                 black_engine: str = "katago_1200", white_engine: str = "katago_400"):
        self.size = size
        self.komi = komi if komi is not None else (6.5 if size <= 13 else 7.5)
        self.black_budget = black_budget
        self.white_budget = white_budget
        self.engine_kind = engine_kind
        self.black_visits = black_visits
        self.white_visits = white_visits
        self.use_llm = use_llm
        self.human_color = human_color      # 非 None 表示这一方由外部（我）落子
        self.black_engine = "human" if human_color == BLACK else black_engine
        self.white_engine = "human" if human_color == WHITE else white_engine
        self.human_q: queue.Queue = queue.Queue()
        self.waiting_human = False
        self._gen = 0                       # 对局代号，重开一次 +1，用来作废在算的旧手
        self.subs: list[queue.Queue] = []
        self.lock = threading.Lock()
        self.thread: threading.Thread | None = None
        self.reset()

    # ---------- 生命周期 ----------

    def reset(self, size: int | None = None, komi: float | None = None):
        self._gen = getattr(self, "_gen", 0) + 1
        if size:
            self.size = size
        if komi is not None:
            self.komi = komi
        elif size:
            self.komi = 6.5 if size <= 13 else 7.5

        self.board = Board(self.size)
        self.turn = BLACK
        self.move_no = 0
        self.history: list[dict] = []      # 每手记录，供回放
        self.curve: list[dict] = []        # 胜率曲线
        self.moves_history: list[list] = []  # GTP 格式的着法序列，KataGo 要用
        self.paused = False
        self.stopped = False
        self._step_pending = False
        self.speed_delay = 0.15            # 每手之间的停顿，方便观看
        self.finished = False
        self.result_text = ""
        self.max_moves = self.size * self.size   # 兜底：纯 MCTS 不会收官，容易互提下不完

        self.engines = {
            BLACK: make_player(self.black_engine, self, self.komi, self.size),
            WHITE: make_player(self.white_engine, self, self.komi, self.size),
        }

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self.stopped = False
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def stop(self):
        self.stopped = True
        self.paused = False

    def resign(self, color: int | None = None):
        """投子认负。"""
        c = self.turn if color is None else color
        who = "黑方" if c == BLACK else "白方"
        self.finished = True
        self.result_text = f"{who}认输"
        self.emit("end", {
            "result": self.result_text,
            "score": 0,
            "moves": self.move_no,
            "captures": {"black": self.board.captures[BLACK],
                         "white": self.board.captures[WHITE]},
        })
        self.emit("state", {"state": self.snapshot()})
        return self.result_text

    def load_position(self, moves: list, size: int | None = None):
        """从着法列表重建局面（用于把训练对局搬到网页上回看）。"""
        from rules import coord_to_idx
        self.reset(size=size or self.size)
        self.history = []
        for i, (c, coord) in enumerate(moves):
            color = BLACK if c == "B" else WHITE
            idx = -1 if coord == "pass" else coord_to_idx(coord, self.size)
            self.board.play(idx, color)
            self.moves_history.append([c, coord])
            self.move_no += 1
            self.history.append({
                "move_no": self.move_no,
                "color": color,
                "idx": idx,
                "coord": coord,
                "winrate": 0.5,
                "visits": 0,
                "sims": 0,
                "elapsed_ms": 0,
                "candidates": [],
                "pv": [],
                "narration": f"第 {self.move_no} 手，{'黑' if color == BLACK else '白'}下在 {coord}。",
                "is_human": False,
                "grid": self.board.grid.copy(),
            })
        self.turn = BLACK if len(moves) % 2 == 0 else WHITE
        self.finished = False
        self.emit("state", {"state": self.snapshot()})
        return self.move_no

    def request_step(self):
        """单步：放行一手，走完继续暂停。"""
        self._step_pending = True

    # ---------- 人机交互 ----------

    def wait_human(self, board: Board, color: int) -> dict | None:
        """阻塞等外部落子，直到 /api/human_move 送来。"""
        self.waiting_human = True
        self.emit("waiting", {"color": color, "move_no": self.move_no + 1})
        t0 = time.time()
        while not self.stopped and time.time() - t0 < 3600:
            try:
                item = self.human_q.get(timeout=0.25)
            except queue.Empty:
                continue
            self.waiting_human = False
            return item
        self.waiting_human = False
        return None

    def human_side(self) -> int | None:
        if self.black_engine == "human":
            return BLACK
        if self.white_engine == "human":
            return WHITE
        return None

    def submit_human(self, coord: str, thought: str = "") -> tuple[bool, str]:
        """外部提交落子。coord 用 GTP 坐标，thought 是我这一手的想法。"""
        from rules import coord_to_idx
        side = self.human_side()
        if side is None:
            return False, "当前对局没有设置手动落子的一方"
        idx = -1 if coord.lower() == "pass" else coord_to_idx(coord, self.size)
        if idx >= 0 and not self.board.is_legal(idx, side):
            return False, f"{coord} 不合法（已占 / 自杀 / 打劫禁着）"

        # 用 KataGo 事后评估我这一手，让胜率曲线和地盘数据保持真实
        wr_self = 0.5
        lead = 0.0
        ownership = None
        try:
            core = get_katago(self.komi)
            after = self.board.clone()
            if idx >= 0:
                after.play(idx, side)
            mv = self.moves_history + [["B" if side == BLACK else "W", coord]]
            next_color = WHITE if side == BLACK else BLACK
            ev = core.analyze(after, next_color, mv, visits=300, komi=self.komi)
            black_wr = ev["winrate"] if next_color == BLACK else 1.0 - ev["winrate"]
            wr_self = black_wr if side == BLACK else 1.0 - black_wr
            lead = ev.get("score_lead") or 0.0
            if side == WHITE:
                lead = -lead
            ownership = ev.get("ownership")
        except Exception:
            pass

        think = {
            "best": {"coord": coord, "idx": idx, "winrate": wr_self,
                     "score_lead": lead, "visits": 0, "prior": 0.0,
                     "share": 0.0, "pv": []},
            "candidates": [],
            "sims": 0,
            "elapsed_ms": 0,
            "winrate": wr_self,
            "narration": thought,
            "ownership": ownership,
            "is_human": True,
        }
        self.human_q.put(think)
        return True, "ok"

    # ---------- 订阅 ----------

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=200)
        with self.lock:
            self.subs.append(q)
        return q

    def unsubscribe(self, q: queue.Queue):
        with self.lock:
            if q in self.subs:
                self.subs.remove(q)

    def emit(self, event: str, data: dict):
        payload = {"event": event, **data}
        with self.lock:
            dead = []
            for q in self.subs:
                try:
                    q.put_nowait(payload)
                except queue.Full:
                    dead.append(q)
            for q in dead:
                self.subs.remove(q)

    # ---------- 状态快照 ----------

    def snapshot(self) -> dict:
        return {
            "size": self.size,
            "komi": self.komi,
            "grid": self.board.grid,
            "turn": self.turn,
            "move_no": self.move_no,
            "captures": {"black": self.board.captures[BLACK],
                         "white": self.board.captures[WHITE]},
            "curve": self.curve,
            "last": self.history[-1] if self.history else None,
            "paused": self.paused,
            "finished": self.finished,
            "result": self.result_text,
            "use_llm": self.use_llm,
            "human_side": self.human_side(),
            "black_engine": self.black_engine,
            "white_engine": self.white_engine,
            "engine_options": [
                {"key": k, "label": v["label"], "group": v.get("group", GROUP_SELF),
                 "kind": v.get("kind", ""), "desc": v.get("desc", "")}
                for k, v in ENGINE_SPECS.items()
            ],
            "engine_groups": ENGINE_GROUPS,
            "engines": {
                "black": {"name": self.engines[BLACK].name,
                          "label": self.engines[BLACK].label,
                          "budget": self.black_budget},
                "white": {"name": self.engines[WHITE].name,
                          "label": self.engines[WHITE].label,
                          "budget": self.white_budget},
            },
        }

    # ---------- 主循环 ----------

    def _loop(self):
        self.emit("state", {"state": self.snapshot()})
        while not self.stopped and not self.finished:
            gen = self._gen
            single = self._step_pending
            if self.paused and not single:
                time.sleep(0.08)
                continue
            self._step_pending = False

            if self.board.is_over() or self.move_no >= self.max_moves:
                self._finish()
                break

            color = self.turn
            engine = self.engines[color]
            self.emit("thinking", {
                "color": color,
                "move_no": self.move_no + 1,
                "name": engine.name,
                "budget": getattr(engine, "visits", None) or getattr(engine, "time_budget", 0),
            })

            t0 = time.monotonic()
            try:
                think = engine.analyze(self.board, color, self.moves_history)
            except Exception as e:                     # 引擎崩了不能卡死对局
                self.emit("error", {"message": f"{engine.name} 出错：{e}"})
                self.finished = True
                break
            elapsed = (time.monotonic() - t0) * 1000

            # 这一手还在算的时候对局被重开了（换模型/换棋盘）：结果作废，
            # 否则旧引擎会往新棋盘上落子，看起来就像「换了模型没生效」。
            if gen != self._gen or self.stopped:
                return

            best = think.get("best")
            if best is None:
                # 无合法手，停一手
                self.board.play(-1, color)
                self._record_pass(color, think, elapsed)
                continue

            idx = best["idx"]
            ok = self.board.play(idx, color)
            if not ok:
                self.emit("error", {"message": f"引擎给出非法手 {best['coord']}"})
                self.finished = True
                break

            self._record_move(color, idx, think, elapsed)
            self.turn = WHITE if color == BLACK else BLACK
            time.sleep(self.speed_delay)
            if single:
                self.paused = True

        if not self.finished:
            self._finish()

    def _record_move(self, color: int, idx: int, think: dict, elapsed: float):
        self.move_no += 1
        best = think["best"]
        wr = best["winrate"]
        is_human = bool(think.get("is_human"))
        if is_human and think.get("narration"):
            narration = think["narration"]
        else:
            narration = build_narration(color, think, self.board, self.komi)

        entry = {
            "move_no": self.move_no,
            "color": color,
            "idx": idx,
            "coord": idx_to_coord(idx, self.size),
            "captured": None,
            "winrate": wr,
            "visits": think["sims"],
            "sims": think["sims"],
            "elapsed_ms": round(elapsed, 1),
            "candidates": think["candidates"],
            "pv": best.get("pv", []),
            "narration": narration,
            "ownership": think.get("ownership"),
            "is_human": is_human,
            "grid": self.board.grid.copy(),
        }
        self.history.append(entry)
        self.moves_history.append(["B" if color == BLACK else "W", entry["coord"]])
        self.curve.append({
            "move_no": self.move_no,
            "winrate": wr,
            "black_winrate": wr if color == BLACK else 1.0 - wr,   # 统一成黑方视角，前端不再推算
            "color": color,
        })
        self.emit("move", {"move": entry})

        # LLM 解说异步补上，先给模板版顶着，别让观众看空白
        if self.use_llm:
            threading.Thread(target=self._narrate_bg,
                             args=(color, self.move_no, entry["coord"], think),
                             daemon=True).start()

    def _narrate_bg(self, color: int, move_no: int, coord: str, think: dict):
        prev = None
        for e in reversed(self.history):
            if e["move_no"] == move_no - 1:
                prev = e["coord"]
                break
        cb = self.board.captures[BLACK]
        cw = self.board.captures[WHITE]
        caps = (cb, cw) if color == BLACK else (cw, cb)   # (我方提子, 被提)
        try:
            import narrator
            text = narrator.narrate(color, move_no, coord, think, self.size, prev, caps)
        except Exception:
            text = None
        if text:
            # 回写到 history，刷新页面也能看到 LLM 版本而不是模板
            for e in self.history:
                if e["move_no"] == move_no:
                    e["narration"] = text
                    break
            self.emit("narration", {"move_no": move_no, "text": text})

    def _record_pass(self, color: int, think: dict, elapsed: float):
        self.move_no += 1
        entry = {
            "move_no": self.move_no,
            "color": color,
            "idx": -1,
            "coord": "pass",
            "winrate": think.get("winrate", 0.5),
            "visits": 0,
            "sims": think.get("sims", 0),
            "elapsed_ms": round(elapsed, 1),
            "candidates": think.get("candidates", []),
            "pv": [],
            "narration": "没有合适的地方下，我停一手。",
            "grid": self.board.grid.copy(),
        }
        self.history.append(entry)
        self.moves_history.append(["B" if color == BLACK else "W", "pass"])
        self.emit("move", {"move": entry})
        self.turn = WHITE if color == BLACK else BLACK

    def _finish(self):
        self.finished = True
        score = self.board.area_score(self.komi)
        if score > 0:
            self.result_text = f"黑胜 {score:.1f} 目"
        elif score < 0:
            self.result_text = f"白胜 {-score:.1f} 目"
        else:
            self.result_text = "和棋"
        self.emit("end", {
            "result": self.result_text,
            "score": round(score, 1),
            "moves": self.move_no,
            "captures": {"black": self.board.captures[BLACK],
                         "white": self.board.captures[WHITE]},
        })
