"""本地服务：标准库 HTTP + SSE 推送，零第三方依赖。

启动：python server.py [端口]
"""

from __future__ import annotations

import json
import os
import queue
import sys
import threading
import time
import webbrowser
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse

ROOT = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(ROOT, "static")

sys.path.insert(0, ROOT)
from engine import Match   # noqa: E402

MATCH: Match | None = None
MIME = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    # ---------- 工具 ----------

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _file(self, path):
        if not os.path.isfile(path):
            self.send_error(404)
            return
        ext = os.path.splitext(path)[1].lower()
        with open(path, "rb") as f:
            body = f.read()
        self.send_response(200)
        self.send_header("Content-Type", MIME.get(ext, "application/octet-stream"))
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    # ---------- GET ----------

    def do_GET(self):
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            self._file(os.path.join(STATIC, "index.html"))
        elif path == "/api/events":
            self._sse()
        elif path == "/api/state":
            self._json(MATCH.snapshot())
        elif path == "/api/games":
            # 训练存下来的对局，供网页回看
            gdir = os.path.join(ROOT, "games")
            items = []
            if os.path.isdir(gdir):
                for fn in sorted(os.listdir(gdir), reverse=True):
                    if not fn.endswith(".json"):
                        continue
                    try:
                        with open(os.path.join(gdir, fn), encoding="utf-8") as f:
                            d = json.load(f)
                        items.append({
                            "tag": d.get("tag", fn[:-5]),
                            "won": d.get("won"),
                            "score": d.get("score"),
                            "kata_visits": d.get("kata_visits"),
                            "bot_color": d.get("bot_color"),
                            "count": len(d.get("moves", [])),
                            "moves": d.get("moves", []),
                        })
                    except Exception:
                        continue
            self._json({"games": items[:60]})
        elif path.startswith("/static/"):
            rel = path[len("/static/"):].replace("/", os.sep)
            self._file(os.path.join(STATIC, rel))
        else:
            self.send_error(404)

    # ---------- POST ----------

    def do_POST(self):
        path = urlparse(self.path).path
        if path not in ("/api/control", "/api/human_move", "/api/load_moves"):
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            payload = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            payload = {}

        if path == "/api/human_move":
            ok, msg = MATCH.submit_human(payload.get("coord", ""), payload.get("thought", ""))
            self._json({"ok": ok, "message": msg})
            return
        if path == "/api/load_moves":
            n = MATCH.load_position(payload.get("moves", []), payload.get("size"))
            self._json({"ok": True, "moves": n})
            return

        action = payload.get("action", "")
        result = {"ok": True, "action": action}

        if action == "start":
            if MATCH.finished:
                MATCH.reset()
            MATCH.paused = False
            MATCH.start()
        elif action == "pause":
            MATCH.paused = True
        elif action == "resume":
            MATCH.paused = False
        elif action == "step":
            MATCH.paused = False
            MATCH.start()
            MATCH.request_step()
        elif action == "reset":
            MATCH.stop()
            time.sleep(0.12)
            size = int(payload.get("size") or MATCH.size)
            MATCH.reset(size=size)
            MATCH.emit("state", {"state": MATCH.snapshot()})
        elif action == "speed":
            v = float(payload.get("value", 0.15))
            MATCH.speed_delay = max(0.0, min(3.0, v))
        elif action == "configure":
            MATCH.stop()
            time.sleep(0.15)
            if payload.get("black"):
                MATCH.black_engine = payload["black"]
            if payload.get("white"):
                MATCH.white_engine = payload["white"]
            size = int(payload.get("size") or MATCH.size)
            komi = payload.get("komi")
            try:
                # 换到大网络时首次加载要等几十秒，浏览器那边会看到「正在切换」
                MATCH.reset(size=size, komi=float(komi) if komi is not None else None)
            except Exception as e:
                result = {"ok": False, "action": action, "error": f"引擎加载失败：{e}"}
                self._json(result)
                return
            MATCH.emit("state", {"state": MATCH.snapshot()})
        elif action == "resign":
            result["result"] = MATCH.resign(int(payload.get("color") or 0) or None)
        elif action == "llm":
            want = bool(payload.get("value"))
            if want:
                try:
                    import narrator
                    if not narrator.available():
                        result = {"ok": False, "error": "ollama 未运行，开启不了解说"}
                        want = False
                    else:
                        threading.Thread(target=narrator.warmup, daemon=True).start()
                except Exception as e:
                    result = {"ok": False, "error": f"解说模块不可用：{e}"}
                    want = False
            MATCH.use_llm = want
            result["use_llm"] = want
        else:
            result = {"ok": False, "error": f"未知指令 {action}"}

        result["state"] = MATCH.snapshot()
        self._json(result)

    # ---------- SSE ----------

    def _sse(self):
        q = MATCH.subscribe()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        try:
            self.wfile.write(b"retry: 1500\n\n")
            # 连上先给一份完整状态，避免刷新后空白
            self._send_event(q, {"event": "state", "state": MATCH.snapshot()})
            self.wfile.flush()
            while True:
                try:
                    ev = q.get(timeout=10)
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    continue
                data = json.dumps(ev, ensure_ascii=False)
                self.wfile.write(f"data: {data}\n\n".encode())
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            MATCH.unsubscribe(q)

    def _send_event(self, q, ev):
        data = json.dumps(ev, ensure_ascii=False)
        self.wfile.write(f"data: {data}\n\n".encode())


def main():
    global MATCH
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    flags = {a for a in sys.argv[1:] if a.startswith("--")}
    port = int(args[0]) if args else 8770

    kind = "mcts" if "--mcts" in flags else "katago"
    print(f"引擎: {'自研 MCTS' if kind == 'mcts' else 'KataGo (CUDA)'}")
    if kind == "katago":
        print("正在加载 KataGo 模型，首次约 5 秒…")

    # LLM 解说默认关闭：开启后每手会占 0.4~1 秒生成，按需打开
    use_llm = "--llm" in flags
    if use_llm:
        try:
            import narrator
            if narrator.available():
                print("解说: 已开启（qwen2.5:7b）")
            else:
                print("解说: 未检测到 ollama，先关着")
                use_llm = False
        except Exception:
            use_llm = False
    else:
        print("解说: 关闭（界面上点「解说」可开启）")

    MATCH = Match(size=9 if "--vs-me" in flags else 19, engine_kind=kind,
                  black_visits=1200, white_visits=400, use_llm=use_llm,
                  human_color=1 if "--vs-me" in flags else None)
    if "--vs-me" in flags:
        print("模式: 人机对局 —— 黑方由我（林晚）落子，白方 KataGo 400 visits")

    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.daemon_threads = True
    url = f"http://127.0.0.1:{port}/"
    print(f"围棋双 AI 对弈  运行中 -> {url}")
    print("Ctrl+C 退出")
    try:
        if "--no-browser" not in flags:
            threading.Timer(0.6, lambda: webbrowser.open(url)).start()
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        MATCH.stop()
        srv.server_close()


if __name__ == "__main__":
    main()
