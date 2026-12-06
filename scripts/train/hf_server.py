"""A trained adapter (or the bare base) behind Ollama's /api/chat, for evaluating it with
the app's own code before it can be put in Ollama. Run with the training environment:

    train\\.venv\\Scripts\\python scripts/train/hf_server.py --base train/base/Qwen3-8B-from-ollama \\
        [--adapter train/runs/ft1/adapter] [--port 11500]

Then point the app at http://127.0.0.1:11500 (scripts/eval_arabic_real.py --ollama-url).
Answers one request at a time, unstreamed -- what the builder asks.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", required=True)
    parser.add_argument("--adapter", default=None)
    parser.add_argument("--port", type=int, default=11500)
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from hf_model import HFModel

    model = HFModel(args.base, adapter=args.adapter)
    print(f"ready: {model.name} on port {args.port}", flush=True)

    class Handler(BaseHTTPRequestHandler):
        def _send(self, status: int, body: dict) -> None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            self._send(200, {"status": "ok", "model": model.name})

        def do_POST(self) -> None:
            if not self.path.startswith("/api/chat"):
                self._send(404, {"error": "only /api/chat"})
                return
            payload = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            options = payload.get("options") or {}
            started = time.time()
            try:
                text = model.chat(
                    payload.get("messages") or [],
                    max_tokens=options.get("num_predict"),
                    temperature=options.get("temperature"),
                    think=payload.get("think"),
                )
            except Exception as exc:
                self._send(500, {"error": f"{type(exc).__name__}: {exc}"})
                return
            print(f"answered in {time.time() - started:.0f}s, {len(text)} characters", flush=True)
            self._send(
                200,
                {"model": payload.get("model"), "message": {"role": "assistant", "content": text},
                 "done": True, "done_reason": "stop"},
            )  # fmt: skip

        def log_message(self, *args: object) -> None:
            return

    HTTPServer(("127.0.0.1", args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
