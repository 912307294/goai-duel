"""通用 GTP 引擎接入。

Sayuri / Pachi / Leela Zero 这些引擎都遵守 GTP（Go Text Protocol，v2），
所以写一个通用适配层，以后加新引擎只要填一行参数，不用再写代码。

GTP 的响应格式是：
    = 结果          （成功）
    ? 错误原因      （失败）
  <空行>            （结束）
引擎启动时还会往 stdout 打诊断（网络结构、显存分配之类），这些不是 GTP 响应，
必须跳过，否则读一次错一次。
"""

from __future__ import annotations

import os
import queue
import subprocess
import threading
import time


class GTPEngine:
    def __init__(self, name: str, exe: str, args: list[str] | None = None,
                 cwd: str | None = None, env_extra_path: str | None = None):
        self.name = name
        self.exe = exe
        self.args = list(args or [])
        self.cwd = cwd or os.path.dirname(exe)
        self.env_extra_path = env_extra_path or os.path.dirname(exe)
        self.proc: subprocess.Popen | None = None
        self.q: queue.Queue = queue.Queue()
        self.lock = threading.Lock()
        self.ready = False

    # ---------- 进程 ----------

    def start(self, timeout: float = 180):
        if self.proc and self.proc.poll() is None:
            return
        env = dict(os.environ)
        env["PATH"] = self.env_extra_path + os.pathsep + env.get("PATH", "")
        self.proc = subprocess.Popen(
            [self.exe] + self.args,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, cwd=self.cwd,
            text=True, bufsize=1, encoding="utf-8", errors="replace", env=env,
        )
        threading.Thread(target=self._reader, daemon=True).start()
        # 发一条最轻的命令探活：模型没加载完会一直阻塞在这里
        self._send("protocol_version", timeout=timeout)
        self.ready = True

    def _reader(self):
        assert self.proc is not None and self.proc.stdout is not None
        for line in self.proc.stdout:
            self.q.put(line)

    def stop(self):
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.stdin.write("quit\n")
                self.proc.stdin.flush()
                self.proc.wait(timeout=5)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass

    # ---------- GTP ----------

    def _readline(self, timeout: float) -> str:
        try:
            return self.q.get(timeout=timeout)
        except queue.Empty:
            raise RuntimeError(f"{self.name} 响应超时")

    def _send(self, command: str, timeout: float = 180) -> list[str]:
        if not self.proc or self.proc.poll() is not None:
            raise RuntimeError(f"{self.name} 进程未运行")
        with self.lock:
            self.proc.stdin.write(command + "\n")
            self.proc.stdin.flush()

            started = False
            out: list[str] = []
            deadline = time.time() + timeout
            while True:
                left = deadline - time.time()
                if left <= 0:
                    raise RuntimeError(f"{self.name} 等待 {command} 超时")
                s = self._readline(left).rstrip("\r\n")

                if not started:
                    if not s:
                        continue                    # 前导空行 / 诊断输出的分隔
                    if s.startswith("="):
                        started = True
                        rest = s[1:].strip()
                        if rest:
                            out.append(rest)
                        continue
                    if s.startswith("?"):
                        return ["?" + s[1:].strip()]
                    continue                        # 引擎诊断行，丢掉
                if s == "":
                    break
                out.append(s)
            return out

    def command(self, cmd: str, timeout: float = 60) -> str:
        lines = self._send(cmd, timeout=timeout)
        return lines[0] if lines else ""


class SayuriEngine(GTPEngine):
    """Sayuri：AlphaZero 路线，Gumbel 搜索 + 乐观策略。"""

    def __init__(self, base_dir: str, playouts: int = 400, threads: int = 2,
                 use_cuda: bool = True):
        if use_cuda:
            exe = os.path.join(base_dir, "cuda", "sayuri-v0.10.0-cuda12-windows-x64",
                               "sayuri-v0.10.0-cuda12-windows-x64.exe")
        else:
            exe = os.path.join(base_dir, "sayuri-v0.10.0-eigen-windows-x64",
                               "sayuri-v0.10.0-eigen-windows-x64.exe")
        weights = os.path.join(base_dir, "sayuri-b12.bin.txt")
        args = [
            "-w", weights,
            "-t", str(threads),
            "-p", str(playouts),
            "--use-optimistic-policy",
            "--friendly-pass",       # 别在胜负已分时还去填死子
            "--quiet",
        ]
        super().__init__("Sayuri", exe, args, cwd=os.path.dirname(exe))
        self.playouts = playouts
        self.state = {"size": 0, "komi": 0.0, "moves": []}

    def sync(self, size: int, komi: float, moves: list):
        """把引擎内部的棋盘对齐到给定历史（只在必要时重开）。"""
        st = self.state
        reuse = st["size"] == size and abs(st["komi"] - komi) < 1e-9 \
            and len(moves) >= len(st["moves"])
        if reuse:
            for i, (_, coord) in enumerate(st["moves"]):
                if str(moves[i][1]).upper() != coord:
                    reuse = False
                    break
        if not reuse:
            self.command("clear_board")
            self.command(f"boardsize {size}")
            self.command(f"komi {komi}")
            st.update(size=size, komi=komi, moves=[])
        for c, coord in moves[len(st["moves"]):]:
            self.command(f"play {'B' if str(c).upper().startswith('B') else 'W'} {coord}")
            st["moves"].append(("B" if str(c).upper().startswith("B") else "W",
                                str(coord).upper()))
        return st["moves"]

    def genmove(self, color: str, size: int, komi: float, moves: list) -> str:
        self.start()
        self.sync(size, komi, moves)
        mv = self.command(f"genmove {color}", timeout=180)
        mv = (mv or "pass").strip()
        if mv and mv.lower() != "pass":
            self.state["moves"].append((color.upper(), mv.upper()))
        return mv
