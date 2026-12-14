"""PhoenixGo 探针：起 GTP 进程，逐条发命令并把响应和时间写进日志。

PhoenixGo 是 TF1 时代的东西（CUDA 9 + cuDNN 7），在 40 系显卡上加载要两分钟，
所以必须后台跑、写日志，不能靠前台等。
"""

import os
import subprocess
import sys
import threading
import time

BASE = r"~/2026-11-13-20-20-56/goai/engines/phoenix/PhoenixGo-win-x64-gpu-with-cuda-v1"
EXE = os.path.join(BASE, "bin", "mcts_main.exe")
CFG = os.path.join(BASE, "etc", "mcts_1gpu_notensorrt.conf")
LOG = r"D:/tmp/phoenix_probe.log"

log = open(LOG, "w", encoding="utf-8", buffering=1)


def w(msg):
    log.write(f"[{time.strftime('%H:%M:%S')}] {msg}\n")


w("启动")
env = dict(os.environ)
env["PATH"] = os.path.join(BASE, "bin") + os.pathsep + env.get("PATH", "")
p = subprocess.Popen([EXE, "--config_path=" + CFG, "--gtp"],
                     stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                     stderr=subprocess.STDOUT, cwd=BASE, text=True,
                     bufsize=1, encoding="utf-8", errors="replace", env=env)

q = []


def reader():
    for line in p.stdout:
        q.append(line.rstrip("\r\n"))


threading.Thread(target=reader, daemon=True).start()


def send(cmd, timeout=600):
    """发一条 GTP 命令，等 '=' 或 '?' 开头的响应行。"""
    t0 = time.time()
    w(f">>> {cmd}")
    p.stdin.write(cmd + "\n")
    p.stdin.flush()
    started = False
    out = []
    while time.time() - t0 < timeout:
        if not q:
            time.sleep(0.05)
            if p.poll() is not None:
                w("进程退出")
                return out
            continue
        s = q.pop(0)
        if not s:
            if started:
                break
            continue
        if not started:
            if s[0] in "=?[":
                started = True
                out.append(s)
            else:
                w(f"    (诊断) {s[:110]}")
            continue
        out.append(s)
    w(f"<<< {time.time()-t0:.1f}s  {out}")
    return out


try:
    send("name")
    send("version")
    send("boardsize 19")
    send("komi 7.5")
    send("time_settings 600 0 0")
    for i in range(3):
        col = "B" if i % 2 == 0 else "W"
        r = send(f"genmove {col}", timeout=300)
        mv = r[-1].replace("=", "").strip() if r else "?"
        if mv and mv.lower() != "pass":
            send(f"play {col} {mv}")
    send("final_score")
    send("quit")
except Exception as e:
    w(f"异常 {e}")
finally:
    try:
        p.kill()
    except Exception:
        pass
    w("结束")
