"""GNU Go 3.8 (WASM) 接入。

GNU Go 是 1989 年起的经典开源围棋引擎，走的是「模式匹配 + 局部死活搜索」，
和 KataGo 的神经网络是两条完全不同的技术路线。这里跑的是它的 WebAssembly 版
（npm 包 gnugo.js，由 GNU Go 3.8 编译而来），通过 Node 常驻进程对外服务。

选它当第二个对手的原因很直接：能拿到、体积小（8.6MB）、不依赖 GPU，
而且棋风跟 KataGo 完全不同——KataGo 下「势」，GNU Go 下「形」。
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
import time

BASE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "engines", "gnugo")


class GNUGoEngine:
    """Node 边车进程的 Python 一侧。一次请求 = 一条 JSON 行。"""

    def __init__(self, base_dir: str = BASE_DIR):
        self.base = base_dir
        self.script = os.path.join(base_dir, "server.js")
        self.proc: subprocess.Popen | None = None
        self.q: queue.Queue = queue.Queue()
        self.lock = threading.Lock()
        self._id = 0
        self.ready = False

    # ---------- 进程 ----------

    def start(self, wait_ready: bool = True):
        if self.proc and self.proc.poll() is None:
            return
        if not os.path.exists(self.script):
            raise RuntimeError(f"缺少 {self.script}")
        self.proc = subprocess.Popen(
            ["node", self.script],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            cwd=self.base, text=True, bufsize=1,
            encoding="utf-8",
        )
        threading.Thread(target=self._reader, daemon=True).start()
        if wait_ready:
            self._wait_hello(20)

    def _reader(self):
        assert self.proc is not None and self.proc.stdout is not None
        for line in self.proc.stdout:
            line = line.strip()
            if line:
                self.q.put(line)

    def _wait_hello(self, timeout: float):
        t0 = time.time()
        while time.time() - t0 < timeout:
            try:
                line = self.q.get(timeout=timeout)
            except queue.Empty:
                break
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            if d.get("hello"):
                self.ready = bool(d.get("ready"))
                return
        raise RuntimeError("GNU Go 加载超时（WASM 没起来）")

    def stop(self):
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.stdin.close()
                self.proc.terminate()
                self.proc.wait(timeout=5)
            except Exception:
                self.proc.kill()

    # ---------- 查询 ----------

    def request(self, payload: dict, timeout: float = 120) -> dict:
        if not self.proc or self.proc.poll() is not None:
            self.start()
        self._id += 1
        payload["id"] = self._id
        with self.lock:
            assert self.proc is not None and self.proc.stdin is not None
            self.proc.stdin.write(json.dumps(payload) + "\n")
            self.proc.stdin.flush()
            deadline = time.time() + timeout
            while time.time() < deadline:
                try:
                    line = self.q.get(timeout=max(0.5, deadline - time.time()))
                except queue.Empty:
                    break
                try:
                    d = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if d.get("id") == self._id:
                    return d
        raise RuntimeError("GNU Go 响应超时")

    def genmove(self, size: int, komi: float, moves: list) -> dict:
        return self.request({
            "cmd": "genmove", "size": size, "komi": komi,
            "moves": [[str(c), str(k)] for c, k in (moves or [])],
        })

    def board(self, size: int, komi: float, moves: list) -> list:
        d = self.request({
            "cmd": "board", "size": size, "komi": komi,
            "moves": [[str(c), str(k)] for c, k in (moves or [])],
        })
        return d.get("board") or []


# 全局单例：加载一次 WASM，两边共用
_CORE: GNUGoEngine | None = None


def get_gnugo() -> GNUGoEngine:
    global _CORE
    if _CORE is None:
        _CORE = GNUGoEngine()
        _CORE.start(wait_ready=True)
    return _CORE
