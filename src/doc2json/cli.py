"""Command line: doc2json convert | serve | worker | schema."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path


def _setup_logging() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for noisy in ("azure.core.pipeline.policies.http_logging_policy", "httpx", "docling", "rapidocr"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="doc2json", description="Dokumente in KI-freundliches JSON umwandeln")
    sub = p.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("convert", help="Dateien lokal konvertieren")
    c.add_argument("inputs", nargs="+", type=Path)
    c.add_argument("-o", "--out", default=".", help="Zielordner oder - für stdout")
    c.add_argument("--no-markdown", action="store_true")
    c.add_argument("--no-chunks", action="store_true")
    c.add_argument("--chunk-max-tokens", type=int)
    c.add_argument("--ocr", choices=["auto", "force", "off"], default="auto")
    c.add_argument("--docling", action="store_true", help="vollständiges DoclingDocument anhängen")

    s = sub.add_parser("serve", help="REST-API starten")
    s.add_argument("--host", default="0.0.0.0")
    s.add_argument("--port", type=int, default=8000)

    w = sub.add_parser("worker", help="Queue-Nachrichten abarbeiten und beenden (Container Apps Job)")
    w.add_argument("--max-messages", type=int)

    sub.add_parser("schema", help="JSON Schema der Ausgabe ausgeben")

    args = p.parse_args(argv)
    _setup_logging()

    if args.cmd == "schema":
        from .schema import json_schema

        json.dump(json_schema(), sys.stdout, ensure_ascii=False, indent=2)
        print()
        return 0

    if args.cmd == "serve":
        import uvicorn

        from .api import create_app

        uvicorn.run(create_app(), host=args.host, port=args.port, log_level="info", timeout_keep_alive=75)
        return 0

    from .config import get_settings
    from .service import Doc2Json, Options

    settings = get_settings()

    if args.cmd == "worker":
        from .storage import Storage
        from .worker import Worker

        svc = Doc2Json(settings)
        n = Worker(settings, svc, Storage(settings)).run(args.max_messages)
        logging.getLogger("doc2json.worker").info("processed %s message(s)", n)
        return 0

    svc = Doc2Json(settings)
    opts = Options(
        markdown=not args.no_markdown,
        chunks=not args.no_chunks,
        chunk_max_tokens=args.chunk_max_tokens,
        ocr=args.ocr,
        include_docling=args.docling,
    )
    rc = 0
    for path in args.inputs:
        try:
            result = svc.convert(path.read_bytes(), path.name, opts)
        except Exception as exc:
            print(f"FEHLER {path}: {type(exc).__name__}: {exc}", file=sys.stderr)
            rc = 1
            continue
        text = json.dumps(result, ensure_ascii=False, indent=2)
        if args.out == "-":
            print(text)
        else:
            out = Path(args.out) / f"{path.name}.json"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(text, encoding="utf-8")
            print(f"{path} -> {out} ({result['source']['format']}, {result['summary']['blocks']} Blöcke, {result['summary']['tables']} Tabellen)")
    return rc


if __name__ == "__main__":
    sys.exit(main())
