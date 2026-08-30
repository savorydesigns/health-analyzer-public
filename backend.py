"""JSON-over-stdio bridge for the Electron GUI.

Reuses the exact same pipeline as the CLI/Tkinter app — no analysis logic is
reimplemented here. Electron's main process spawns this script and exchanges
newline-delimited JSON:

    request  : {"id": N, "cmd": "load"|"analyze", "args": {...}}
    response : {"id": N, "ok": true, "result": {...}}
             | {"id": N, "ok": false, "error": "message"}

Only stdout carries protocol JSON; everything else (spaCy/anthropic chatter)
goes to stderr.
"""

import json
import os
import sys

import analyzer
import main as cli  # reuse _load (detect + parse + 3-layer scrub)
import report
import scrubber


def _handle(cmd, args):
    if cmd == "load":
        kind, payload = cli._load(args["path"])
        if kind == "text":
            return {
                "kind": "text",
                "scrubbed_text": payload["scrubbed_text"],
                "age_bucket": payload.get("age_bucket"),
            }
        return {"kind": "dict", "record": payload}

    if cmd == "analyze":
        key = (args.get("api_key") or "").strip()
        if key:
            os.environ["ANTHROPIC_API_KEY"] = key
        intake = {k: scrubber.scrub_text(v) for k, v in (args.get("intake") or {}).items()}
        model = args.get("model") or analyzer.MODEL
        labs_only = bool(args.get("labs_only"))
        if args.get("kind") == "text":
            analysis = analyzer.analyze_text(
                args["scrubbed_text"], args.get("age_bucket"), intake,
                labs_only=labs_only, model=model,
            )
        else:
            analysis = analyzer.analyze(
                args["record"], intake, labs_only=labs_only, model=model
            )
        filename, content = report.save_report(analysis)
        return {"filename": os.path.abspath(filename), "content": content}

    raise ValueError(f"unknown command: {cmd}")


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        rid = req.get("id")
        try:
            out = {"id": rid, "ok": True, "result": _handle(req.get("cmd"), req.get("args") or {})}
        except Exception as exc:  # surface a clean message to the UI
            out = {"id": rid, "ok": False, "error": str(exc)}
        sys.stdout.write(json.dumps(out) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
