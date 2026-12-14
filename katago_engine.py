"""KataGo 引擎接入（analysis 模式，常驻单进程）。

一个进程同时服务黑白双方——CPU/GPU 上加载模型很贵，没必要开两份。
每次查询带完整 moves 历史，KataGo 是无状态分析，棋盘合法性仍由 rules.py 负责。

输出转换成和 mcts.MCTS 完全一致的结构，上层调度和前端不用区分。
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
import time

from rules import coord_to_idx


class KataGoEngine:
    def __init__(self, name: str, visits: int, base_dir: str, komi: float = 7.5,
                 model_path: str | None = None):
        self.name = name
        self.visits = visits
        self.base = base_dir
        self.komi = komi
        self.exe = os.path.join(base_dir, "pkg", "Library", "bin", "katago.exe")
        self.cfg = os.path.join(base_dir, "config", "analysis.cfg")
        self.model = model_path or os.path.join(base_dir, "kata1-b18c384nbt.bin.gz")
        self.log_path = os.path.join(base_dir, "logs", "engine.err")
        self.proc: subprocess.Popen | None = None
        self.q: queue.Queue = queue.Queue()
        self.lock = threading.Lock()
        self._id = 0
        self._errf = None

    @property
    def label(self) -> str:
        return f"{self.name} · {self.visits} visits"

    # ---------- 进程管理 ----------

    def start(self, wait_ready: bool = True):
        if self.proc and self.proc.poll() is None:
            return
        os.makedirs(os.path.dirname(self.log_path), exist_ok=True)
        self._errf = open(self.log_path, "w", encoding="utf-8", errors="ignore")
        env = dict(os.environ)
        env["PATH"] = os.path.dirname(self.exe) + os.pathsep + env.get("PATH", "")
        self.proc = subprocess.Popen(
            [self.exe, "analysis", "-config", self.cfg, "-model", self.model],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=self._errf, cwd=os.path.dirname(self.exe),
            text=True, bufsize=1, env=env,
        )
        threading.Thread(target=self._reader, daemon=True).start()
        if wait_ready:
            self._wait_ready(120)

    def _reader(self):
        assert self.proc is not None and self.proc.stdout is not None
        for line in self.proc.stdout:
            line = line.strip()
            if line:
                self.q.put(line)

    def _wait_ready(self, timeout: float):
        t0 = time.time()
        while time.time() - t0 < timeout:
            try:
                with open(self.log_path, encoding="utf-8", errors="ignore") as f:
                    if "ready to begin" in f.read():
                        return
            except OSError:
                pass
            if self.proc.poll() is not None:
                raise RuntimeError(f"KataGo 启动失败，退出码 {self.proc.returncode}")
            time.sleep(0.3)
        raise RuntimeError("KataGo 启动超时")

    def stop(self):
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.stdin.close()
                self.proc.terminate()
                self.proc.wait(timeout=8)
            except Exception:
                self.proc.kill()
        if self._errf:
            self._errf.close()

    # ---------- 查询 ----------

    def analyze(self, board, color: int, moves: list | None = None,
                visits: int | None = None, komi: float | None = None) -> dict:
        if not self.proc or self.proc.poll() is not None:
            self.start()
        self._id += 1
        rid = str(self._id)
        req = {
            "id": rid,
            "moves": moves or [],
            "rules": "chinese",
            "komi": self.komi if komi is None else komi,
            "boardXSize": board.size,
            "boardYSize": board.size,
            "maxVisits": int(visits or self.visits),
            "includeOwnership": True,
            "includePolicy": False,
        }
        t0 = time.time()
        with self.lock:
            assert self.proc is not None and self.proc.stdin is not None
            self.proc.stdin.write(json.dumps(req) + "\n")
            self.proc.stdin.flush()
            deadline = time.time() + 240
            resp = None
            while time.time() < deadline:
                try:
                    line = self.q.get(timeout=max(1.0, deadline - time.time()))
                except queue.Empty:
                    break
                try:
                    d = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if str(d.get("id")) == rid:
                    resp = d
                    break
        if resp is None:
            raise RuntimeError("KataGo 查询超时")
        elapsed = (time.time() - t0) * 1000
        return self._convert(resp, board.size, elapsed, color)

    def _convert(self, resp: dict, size: int, elapsed: float, color: int) -> dict:
        root = resp.get("rootInfo", {})
        total = max(1, int(root.get("visits", 1)))
        infos = resp.get("moveInfos", []) or []
        cands = []
        for m in infos[:8]:
            mv = m.get("move", "pass")
            idx = -1 if mv.lower() == "pass" else coord_to_idx(mv, size)
            pv = list(m.get("pv", []))[:8]
            cands.append({
                "idx": idx,
                "coord": mv,
                "visits": int(m.get("visits", 0)),
                "winrate": float(m.get("winrate", 0.5)),
                "score_lead": float(m.get("scoreLead", 0.0)),
                "prior": float(m.get("prior", 0.0)),
                "share": round(int(m.get("visits", 0)) / total, 3),
                "pv": pv,
            })
        if not cands:
            return {"candidates": [], "best": None, "sims": total,
                    "elapsed_ms": round(elapsed, 1),
                    "winrate": float(root.get("winrate", 0.5)),
                    "ownership": resp.get("ownership"),
                    "should_pass": True}
        return {
            "candidates": cands,
            "best": cands[0],
            "sims": total,
            "elapsed_ms": round(elapsed, 1),
            "winrate": cands[0]["winrate"],
            "score_lead": cands[0]["score_lead"],
            "ownership": resp.get("ownership"),
        }


class KataGoPlayer:
    """把共享的 KataGo 进程包装成一个「棋手」，各自带不同的 visits。"""

    def __init__(self, core: KataGoEngine, name: str, visits: int, komi: float = 7.5):
        self.core = core
        self.name = name
        self.visits = visits
        self.komi = komi

    @property
    def label(self) -> str:
        return f"{self.name} · {self.visits} visits"

    def analyze(self, board, color: int, moves: list | None = None) -> dict:
        return self.core.analyze(board, color, moves, visits=self.visits, komi=self.komi)
