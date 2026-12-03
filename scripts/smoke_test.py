"""Smoke test against a running doc2json API (used in CI, also handy after a deployment).

    python scripts/smoke_test.py https://<app>.azurecontainerapps.io <api-key> tests/fixtures

Uploads every fixture to /v1/convert, checks a few known facts per file and
prints a Markdown report (also appended to $GITHUB_STEP_SUMMARY when set).
Only the Python standard library is used.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

# file -> list of (description, check(result) -> bool)
CHECKS = {
    "angebot.docx": [
        ("Überschriften mit Ebenen", lambda r: [o["level"] for o in r["outline"]][:3] == [0, 1, 1]),
        ("Tabellenzeile intakt", lambda r: row(r, ["2", "Workshop-Durchführung", "2,0", "2.800,00"])),
        ("Kopf-/Fußzeile", lambda r: any(b["type"] == "page_header" for b in r["blocks"])),
        ("Autor", lambda r: r["metadata"].get("author") == "Max Mustermann"),
    ],
    "kundenliste.xlsx": [
        ("3 getrennte Tabellen", lambda r: len(r["tables"]) == 3),
        ("Formelwert", lambda r: row(r, ["Summe", "266750.75"])),
    ],
    "projektstatus.pptx": [
        ("Sprechernotiz", lambda r: any(b["type"] == "note" for b in r["blocks"])),
        ("Diagrammdaten", lambda r: any(p.get("chart_data") for p in r["pictures"])),
    ],
    "angebot.doc": [("Altformat .doc", lambda r: row(r, ["2", "Workshop-Durchführung", "2,0", "2.800,00"]))],
    "kundenliste.xls": [("Altformat .xls", lambda r: row(r, ["10002", "Beta Kliniken AG"]))],
    "projektstatus.ppt": [("Altformat .ppt", lambda r: "Erkennungsrate 87 Prozent" in text(r))],
    "anfrage.eml": [("E-Mail-Text", lambda r: "Wartungsvertrag" in text(r))],
    "messwerte.csv": [("CSV-Zeile", lambda r: row(r, ["P-301", "7,8", "64"]))],
    "seite.html": [("HTML-Überschrift", lambda r: r["outline"] and r["outline"][0]["text"] == "Servicezeiten")],
    "wartungsbericht.pdf": [
        ("2 Seiten", lambda r: r["source"].get("page_count") == 2),
        ("Tabellenzeile intakt", lambda r: row(r, ["P-301", "7,8", "64", "kritisch"])),
        ("Text Seite 2", lambda r: any("VibroCheck 200" in b.get("text", "") and b.get("page") == 2 for b in r["blocks"])),
        ("Überschrift erkannt", lambda r: any(o["text"] == "Messwerte" for o in r["outline"])),
    ],
    "scan_wartungsbericht.pdf": [
        ("OCR Fließtext", lambda r: "Pumpe P-301" in text(r)),
        ("OCR Tabelle", lambda r: bool(r["tables"])),
        ("OCR Tabellenzeile intakt", lambda r: row(r, ["P-301", "7,8", "64", "kritisch"])),
    ],
    "scan_seite.png": [("Bild per OCR", lambda r: "Pumpenstation" in text(r))],
}


def text(r) -> str:
    return " ".join(b.get("text", "") for b in r["blocks"])


def row(r, cells) -> bool:
    for t in r["tables"]:
        for rw in [t["columns"]] + t["rows"]:
            vals = [c for c in rw if c]
            if any(vals[i : i + len(cells)] == cells for i in range(len(vals))):
                return True
    return False


def post_file(base: str, key: str, path: Path) -> tuple[int, dict, float]:
    boundary = uuid.uuid4().hex
    body = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{path.name}\"\r\n"
        "Content-Type: application/octet-stream\r\n\r\n"
    ).encode() + path.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(
        f"{base}/v1/convert", data=body, method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}", "X-API-Key": key},
    )
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=300) as resp:
            return resp.status, json.loads(resp.read()), time.perf_counter() - t0
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}"), time.perf_counter() - t0


def wait_ready(base: str, timeout: float = 600) -> float:
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < timeout:
        try:
            with urllib.request.urlopen(f"{base}/readyz", timeout=5) as r:
                if r.status == 200:
                    return time.perf_counter() - t0
        except (urllib.error.URLError, ConnectionError, TimeoutError):
            pass
        time.sleep(3)
    raise SystemExit(f"API nach {timeout}s nicht bereit")


def main() -> int:
    base, key, folder = sys.argv[1].rstrip("/"), sys.argv[2], Path(sys.argv[3])
    ready = wait_ready(base)
    lines = [
        "## doc2json Smoke-Test", "", f"API bereit nach {ready:.0f} s (Modelle geladen).", "",
        "| Datei | Format | Blöcke | Tabellen | Dauer | Prüfungen |", "|---|---|---|---|---|---|",
    ]
    failed = 0
    for name, checks in CHECKS.items():
        status, result, secs = post_file(base, key, folder / name)
        if status != 200:
            failed += 1
            lines.append(f"| {name} | HTTP {status} | | | {secs:.1f} s | ❌ {result.get('message', '')[:80]} |")
            continue
        verdicts = []
        for desc, fn in checks:
            try:
                ok = bool(fn(result))
            except Exception:
                ok = False
            failed += 0 if ok else 1
            verdicts.append(f"{'✅' if ok else '❌'} {desc}")
        s = result["summary"]
        lines.append(f"| {name} | {result['source']['format']} | {s['blocks']} | {s['tables']} | {secs:.1f} s | {'<br>'.join(verdicts)} |")
    lines += ["", f"**{'Alles bestanden' if not failed else f'{failed} Prüfung(en) fehlgeschlagen'}**"]
    report = "\n".join(lines)
    print(report)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write(report + "\n")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
