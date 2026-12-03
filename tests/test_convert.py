"""End-to-end conversion against known ground truth.

Office, e-mail, CSV and HTML need no ML models and always run. PDF and scan
tests are marked `models` and run in the container build, where the Docling
models are baked in.
"""

import pytest

from doc2json.schema import Doc2JsonResult
from doc2json.service import Options


def convert(service, fixture_bytes, name, **opts):
    result = service.convert(fixture_bytes(name), name, Options(**opts))
    Doc2JsonResult.model_validate(result)  # output always matches the published schema
    return result


def blocks_of(result, btype):
    return [b for b in result["blocks"] if b["type"] == btype]


def find_row(result, cells):
    for t in result["tables"]:
        for row in [t["columns"]] + t["rows"]:
            if [c for c in row if c][: len(cells)] == cells:
                return t
    return None


def test_word(service, fixture_bytes):
    r = convert(service, fixture_bytes, "angebot.docx")
    assert r["source"]["format"] == "docx"
    assert r["metadata"]["author"] == "Max Mustermann"
    assert [(o["text"], o["level"]) for o in r["outline"]][:3] == [
        ("Angebot KI-Workshop", 0),
        ("1 Ausgangslage", 1),
        ("2 Leistungsumfang", 1),
    ]
    items = blocks_of(r, "list_item")
    assert [b["text"] for b in items[3:]] == ["Vorgespräch (remote)", "Workshop vor Ort", "Ergebnisdokumentation"]
    assert items[3]["list"]["ordered"] is True and items[0]["list"]["ordered"] is False
    assert items[0]["section_path"] == ["Angebot KI-Workshop", "2 Leistungsumfang", "2.1 Workshop-Module"]
    t = r["tables"][0]
    assert t["columns"] == ["Position", "Leistung", "Personentage", "Betrag (EUR)"]
    assert ["2", "Workshop-Durchführung", "2,0", "2.800,00"] in t["rows"]
    assert {"row": 4, "col": 0, "row_span": 1, "col_span": 3, "text": "Summe netto"} in t["merged_cells"]
    assert [b["text"] for b in blocks_of(r, "page_header")] == ["Muster GmbH | Vertraulich"]
    assert [b["text"] for b in blocks_of(r, "page_footer")] == ["Seite 1 | Angebot 2026-117"]
    assert r["chunks"] and all(c["token_estimate"] <= 600 for c in r["chunks"])
    assert any("| Workshop-Durchführung" in c["text"] for c in r["chunks"])
    assert "## 3 Kosten" in r["markdown"]


def test_word_options_off(service, fixture_bytes):
    r = convert(service, fixture_bytes, "angebot.docx", markdown=False, chunks=False)
    assert "markdown" not in r and "chunks" not in r


def test_excel_keeps_separate_tables_and_values(service, fixture_bytes):
    r = convert(service, fixture_bytes, "kundenliste.xlsx")
    assert r["source"]["sheets"] == ["Kunden", "Tickets"]
    by_range = {(t["sheet"], t["cell_range"]): t for t in r["tables"]}
    assert set(by_range) == {("Kunden", "A1:E5"), ("Kunden", "H1:I3"), ("Tickets", "A1:D3")}
    kunden = by_range[("Kunden", "A1:E5")]
    assert kunden["columns"][:2] == ["Kundennr", "Firma"]
    assert ["10002", "Beta Kliniken AG", "Diepholz", "98000", "2026-10-21"] in kunden["rows"]
    assert kunden["rows"][-1][3] == "266750.75"  # formula result, not the formula
    assert by_range[("Kunden", "H1:I3")]["rows"] == [["Süd", "Frau Weber"], ["Nord", "Herr Schulz"]]


def test_powerpoint_notes_tables_charts(service, fixture_bytes):
    r = convert(service, fixture_bytes, "projektstatus.pptx")
    assert r["source"]["slide_count"] == 4
    assert [o["text"] for o in r["outline"]] == ["Projektstatus Voicebot", "Meilensteine", "Risiken", "Anrufvolumen"]
    notes = blocks_of(r, "note")
    assert notes and "Budgetfreigabe" in notes[0]["text"] and notes[0]["slide"] == 2
    assert find_row(r, ["Datenqualität", "mittel", "Bereinigung der Stammdaten"])["slide"] == 3
    chart = r["pictures"][0]["chart_data"]
    assert ["Nov", "1610"] in chart["rows"]


@pytest.mark.parametrize("name", ["angebot.doc", "kundenliste.xls", "projektstatus.ppt"])
def test_legacy_office(service, fixture_bytes, name):
    r = convert(service, fixture_bytes, name)
    assert r["source"]["format"] == name.rsplit(".", 1)[1]
    text = " ".join(b.get("text", "") for b in r["blocks"]) + " ".join(" ".join(" ".join(x) for x in t["rows"]) for t in r["tables"])
    assert any(s in text for s in ("Workshop-Durchführung", "Alpha Dental GmbH", "Erkennungsrate 87 Prozent"))


def test_email_csv_html(service, fixture_bytes):
    eml = convert(service, fixture_bytes, "anfrage.eml")
    assert "Wartungsvertrag" in " ".join(b.get("text", "") for b in eml["blocks"])
    csv = convert(service, fixture_bytes, "messwerte.csv")
    assert find_row(csv, ["P-301", "7,8", "64"])
    html = convert(service, fixture_bytes, "seite.html")
    assert html["outline"][0]["text"] == "Servicezeiten"


@pytest.mark.models
def test_pdf_digital(service, fixture_bytes):
    r = convert(service, fixture_bytes, "wartungsbericht.pdf")
    assert r["source"]["page_count"] == 2
    t = find_row(r, ["P-301", "7,8", "64", "kritisch"])
    assert t is not None and t["page"] == 1 and len(t["bbox"]) == 4
    assert any("VibroCheck 200" in b.get("text", "") and b["page"] == 2 for b in r["blocks"])
    assert any(o["text"] == "Messwerte" for o in r["outline"])


@pytest.mark.models
def test_pdf_scan_ocr(service, fixture_bytes):
    r = convert(service, fixture_bytes, "scan_wartungsbericht.pdf")
    text = " ".join(b.get("text", "") for b in r["blocks"])
    assert "Pumpe P-301" in text
    assert r["tables"], "Tabelle im Scan nicht erkannt"
    flat = [c for t in r["tables"] for row in t["rows"] for c in row]
    assert "kritisch" in flat and "7,8" in flat


@pytest.mark.models
def test_image_ocr(service, fixture_bytes):
    r = convert(service, fixture_bytes, "scan_seite.png")
    assert r["source"]["family"] == "image"
    assert "Pumpenstation" in " ".join(b.get("text", "") for b in r["blocks"])
