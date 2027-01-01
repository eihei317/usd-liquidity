"""Windows local deployment launcher; no external services are exposed."""
from pathlib import Path
import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.request
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
HOST, PORT = "127.0.0.1", 8790
URL = f"http://{HOST}:{PORT}"
INDEX = "/frontend/usd-liquidity-monitor/index.html"
ALLOWED = {
    "/frontend/usd-liquidity-monitor/" + name
    for name in ("styles.css", "app.js", "data.js", "chart.min.js",
                 "dashboard_data.json", "analysis.json")
} | {"/output/latest/dashboard_data.json", "/output/latest/analysis.json"}

def published_artifact(output, name):
    """Verify the selected immutable file before returning it to a local browser."""
    pointer = json.loads((output / "current.json").read_text(encoding="utf-8"))
    run = output / pointer["directory"]
    raw = (run / "manifest.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != pointer["manifest_sha256"]:
        raise ValueError("Dashboard manifest verification failed")
    manifest = json.loads(raw)
    if manifest["run_id"] != pointer["run_id"] or run.name != pointer["run_id"]:
        raise ValueError("Dashboard version mismatch")
    files = manifest["files"]
    if name == "dashboard.local.html" and name not in files:
        name = "dashboard.html"  # Older runs had only a portable page.
    payload = (run / name).read_bytes()
    if hashlib.sha256(payload).hexdigest() != files[name]:
        raise ValueError("Dashboard verification failed")
    return run, payload


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def send_dashboard(self):
        try:
            _, page = published_artifact(ROOT / "output", "dashboard.local.html")
        except (KeyError, OSError, ValueError):
            self.send_error(503, "No verified dashboard is available")
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(page)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(page)

    def do_GET(self):
        from urllib.parse import urlsplit
        path = urlsplit(self.path).path
        if path == INDEX:
            return self.send_dashboard()
        if path == "/output/current_bundle.json":
            try:
                run, raw = published_artifact(ROOT / "output", "bundle.json")
                payload = json.loads(raw)
                if payload["run_id"] != run.name:
                    raise ValueError("Bundle version mismatch")
            except (KeyError, OSError, ValueError):
                self.send_error(503, "No verified bundle is available")
                return
            from scripts.squeeze_gex import DB_NAME as GEX_DB_NAME, add_to_local_dashboard
            add_to_local_dashboard(payload['dashboard'], run/'work/output'/GEX_DB_NAME)
            if "daily_brief" not in payload:
                from scripts.daily_brief import build_daily_brief
                payload["daily_brief"] = build_daily_brief(payload["analysis"], payload.get("investment_facts", {}))
            state=ROOT/"output/latest_attempt.json"
            payload["latest_attempt"]=json.loads(state.read_text(encoding="utf-8")) if state.exists() else None
            body=json.dumps(payload,ensure_ascii=False).encode("utf-8")
            self.send_response(200);self.send_header("Content-Type","application/json; charset=utf-8");self.send_header("Content-Length",str(len(body)));self.end_headers();self.wfile.write(body);return
        if path == "/health":
            body = json.dumps({"app": "usd-liquidity", "root": str(ROOT),
                               "pid": os.getpid()}, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/":
            self.send_response(302)
            self.send_header("Location", INDEX)
            self.end_headers()
            return
        if path not in ALLOWED:
            self.send_error(404)
            return
        super().do_GET()

    def do_HEAD(self):
        from urllib.parse import urlsplit
        path = urlsplit(self.path).path
        if path == INDEX:
            return self.send_dashboard()
        if path not in ALLOWED:
            self.send_error(404)
            return
        super().do_HEAD()

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

def health():
    try:
        with urllib.request.urlopen(URL + "/health", timeout=2) as response:
            state = json.load(response)
        if state.get("app") == "usd-liquidity" and state.get("root") == str(ROOT):
            return state
    except Exception:
        pass
    return None

def launch(open_browser=True):
    if not health():
        logs = ROOT / "logs"
        logs.mkdir(exist_ok=True)
        with (logs / "server.log").open("ab") as log:
            process = subprocess.Popen(
                [sys.executable, "-X", "utf8", "-u", str(Path(__file__).resolve()), "serve"],
                cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        for _ in range(40):
            if health():
                break
            if process.poll() is not None:
                raise SystemExit("启动失败，请查看 logs/server.log（端口 8790 可能被占用）。")
            time.sleep(0.25)
        else:
            raise SystemExit("服务启动超时，请查看 logs/server.log。")
    print("仪表盘已启动：" + URL)
    if open_browser:
        webbrowser.open(URL)

def update():
    return subprocess.run([sys.executable, "-B", "-X", "utf8", "-u", str(ROOT / "scripts/pipeline.py"), "update"], cwd=ROOT).returncode



def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("serve", "launch", "update", "stop", "status"))
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    if args.action == "serve":
        print(URL, flush=True)
        ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
    elif args.action == "launch":
        launch(not args.no_browser)
    elif args.action == "update":
        return update()
    elif args.action == "status":
        print(json.dumps(health() or {"status": "stopped"}, ensure_ascii=False))
    elif args.action == "stop":
        state = health()
        if state:
            import signal
            os.kill(state["pid"], signal.SIGTERM)
            print("本地仪表盘服务已停止。")
        else:
            print("服务当前未运行。")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
