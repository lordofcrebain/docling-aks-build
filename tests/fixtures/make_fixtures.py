"""Erzeugt die Testdokumente mit bekannter Ground Truth.

Braucht python-docx, openpyxl, python-pptx, Pillow, LibreOffice (soffice) und poppler (pdftoppm).
Aufruf: python tests/fixtures/make_fixtures.py
"""
import os, shutil, subprocess, datetime
from pathlib import Path
from docx import Document
from docx.shared import Pt, Inches
from openpyxl import Workbook
from openpyxl.styles import Font
from pptx import Presentation
from pptx.util import Inches as PInches, Pt as PPt
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE
from PIL import Image, ImageDraw

OUT = Path(__file__).parent

# ---------- DOCX: Angebot ----------
d = Document()
cp = d.core_properties
cp.title = "Angebot KI-Workshop"; cp.author = "Max Mustermann"; cp.subject = "Angebot 2026-117"
sec = d.sections[0]
sec.header.paragraphs[0].text = "Muster GmbH | Vertraulich"
sec.footer.paragraphs[0].text = "Seite 1 | Angebot 2026-117"
d.add_heading("Angebot KI-Workshop", level=0)
d.add_heading("1 Ausgangslage", level=1)
d.add_paragraph("Die Stadtwerke Beispielstadt möchten Einsatzfelder für generative KI im Kundenservice identifizieren. "
                "Grundlage sind 4.200 Kundenanfragen pro Monat.")
d.add_heading("2 Leistungsumfang", level=1)
d.add_heading("2.1 Workshop-Module", level=2)
for t in ["Use-Case-Ideation mit Fachbereichen", "Bewertung nach Nutzen und Machbarkeit", "Roadmap und nächste Schritte"]:
    d.add_paragraph(t, style="List Bullet")
d.add_heading("2.2 Ablauf", level=2)
for t in ["Vorgespräch (remote)", "Workshop vor Ort", "Ergebnisdokumentation"]:
    d.add_paragraph(t, style="List Number")
d.add_heading("3 Kosten", level=1)
tbl = d.add_table(rows=1, cols=4); tbl.style = "Table Grid"
for c, h in zip(tbl.rows[0].cells, ["Position", "Leistung", "Personentage", "Betrag (EUR)"]):
    c.text = h
rows = [("1", "Vorbereitung", "1,5", "2.100,00"), ("2", "Workshop-Durchführung", "2,0", "2.800,00"),
        ("3", "Dokumentation", "1,0", "1.400,00")]
for r in rows:
    cells = tbl.add_row().cells
    for c, v in zip(cells, r): c.text = v
last = tbl.add_row().cells
m = last[0].merge(last[2]); m.text = "Summe netto"; last[3].text = "6.300,00"
d.add_paragraph("Alle Preise zzgl. gesetzlicher MwSt. Gültig bis 31.01.2027.")
img = Image.new("RGB", (400, 150), "white"); dr = ImageDraw.Draw(img)
dr.rectangle([10, 10, 390, 140], outline="black"); dr.text((30, 60), "Logo Muster GmbH", fill="black")
img.save("/tmp/logo.png"); d.add_picture("/tmp/logo.png", width=Inches(2))
d.save(OUT / "angebot.docx")

# ---------- XLSX: Kundenliste (2 Sheets, 2 Tabellen in einem Sheet, Formel, Datum) ----------
wb = Workbook(); ws = wb.active; ws.title = "Kunden"
hdr = ["Kundennr", "Firma", "Ort", "Umsatz 2026 (EUR)", "Letzter Kontakt"]
ws.append(hdr)
for c in ws[1]: c.font = Font(bold=True)
data = [(10001, "Alpha Dental GmbH", "Bietigheim", 125000.50, datetime.date(2026, 11, 3)),
        (10002, "Beta Kliniken AG", "Diepholz", 98000.00, datetime.date(2026, 10, 21)),
        (10003, "Gamma Stadtwerke", "Bad Salzuflen", 43750.25, datetime.date(2026, 9, 14))]
for r in data: ws.append(r)
ws.append(["", "Summe", "", "=SUM(D2:D4)", ""])
# zweite Tabelle im selben Sheet, mit Abstand
ws["H1"] = "Region"; ws["I1"] = "Ansprechpartner"
ws["H2"] = "Süd"; ws["I2"] = "Frau Weber"
ws["H3"] = "Nord"; ws["I3"] = "Herr Schulz"
ws2 = wb.create_sheet("Tickets")
ws2.append(["Ticket", "Kundennr", "Status", "Priorität"])
ws2.append(["T-501", 10001, "offen", "hoch"])
ws2.append(["T-502", 10003, "erledigt", "niedrig"])
wb.properties.creator = "Max Mustermann"; wb.properties.title = "Kundenliste"
wb.save(OUT / "kundenliste.xlsx")
# Formelwert berechnen lassen (LibreOffice-Roundtrip), damit gecachter Wert existiert
tmpd = Path("/tmp/xlsx_rt"); shutil.rmtree(tmpd, ignore_errors=True); tmpd.mkdir()
subprocess.run(["soffice", "--headless", "--convert-to", "xlsx", "--outdir", str(tmpd), str(OUT / "kundenliste.xlsx")],
               capture_output=True, timeout=120)
if (tmpd / "kundenliste.xlsx").exists():
    shutil.copy(tmpd / "kundenliste.xlsx", OUT / "kundenliste.xlsx")

# ---------- PPTX: Projektstatus (Titel, Bullets, Tabelle, Chart, Notizen) ----------
p = Presentation()
s = p.slides.add_slide(p.slide_layouts[0])
s.shapes.title.text = "Projektstatus Voicebot"; s.placeholders[1].text = "Lenkungskreis Dezember 2026"
s = p.slides.add_slide(p.slide_layouts[1])
s.shapes.title.text = "Meilensteine"
tf = s.placeholders[1].text_frame; tf.text = "Go-Live Pilot erreicht"
for t in ["Erkennungsrate 87 Prozent", "Nächster Schritt: Rollout auf zwei weitere Standorte"]:
    tf.add_paragraph().text = t
s.notes_slide.notes_text_frame.text = "Sprechernotiz: Budgetfreigabe im Januar ansprechen."
s = p.slides.add_slide(p.slide_layouts[5])
s.shapes.title.text = "Risiken"
gt = s.shapes.add_table(3, 3, PInches(0.5), PInches(1.5), PInches(9), PInches(1.5)).table
for i, row in enumerate([("Risiko", "Wahrscheinlichkeit", "Maßnahme"),
                         ("Datenqualität", "mittel", "Bereinigung der Stammdaten"),
                         ("Akzeptanz", "niedrig", "Schulung der Hotline")]):
    for j, v in enumerate(row): gt.cell(i, j).text = v
s = p.slides.add_slide(p.slide_layouts[5])
s.shapes.title.text = "Anrufvolumen"
cd = CategoryChartData(); cd.categories = ["Sep", "Okt", "Nov"]; cd.add_series("Anrufe", (1200, 1450, 1610))
s.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, PInches(1), PInches(1.5), PInches(8), PInches(4.5), cd)
p.core_properties.author = "Max Mustermann"
p.save(OUT / "projektstatus.pptx")

# ---------- PDF (digital, 2 Seiten): Wartungsbericht via LibreOffice ----------
w = Document()
w.add_heading("Wartungsbericht Pumpenstation 3", level=0)
w.add_heading("Zusammenfassung", level=1)
w.add_paragraph("Bei der Inspektion am 12.11.2026 wurden an Pumpe P-301 erhöhte Vibrationswerte festgestellt.")
w.add_heading("Messwerte", level=1)
t = w.add_table(rows=1, cols=4); t.style = "Table Grid"
for c, h in zip(t.rows[0].cells, ["Aggregat", "Vibration (mm/s)", "Temperatur (°C)", "Bewertung"]): c.text = h
for r in [("P-301", "7,8", "64", "kritisch"), ("P-302", "2,1", "51", "in Ordnung"), ("L-310", "3,4", "47", "beobachten")]:
    for c, v in zip(t.add_row().cells, r): c.text = v
w.add_heading("Empfehlungen", level=1)
for x in ["Lager an P-301 innerhalb von 14 Tagen tauschen", "Lüfter L-310 im nächsten Intervall erneut messen"]:
    w.add_paragraph(x, style="List Bullet")
w.add_page_break()
w.add_heading("Anhang: Prüfprotokoll", level=1)
w.add_paragraph("Prüfer: Herr Schulz. Messgerät: VibroCheck 200, kalibriert am 01.10.2026.")
w.save("/tmp/wartungsbericht.docx")
subprocess.run(["soffice", "--headless", "--convert-to", "pdf", "--outdir", str(OUT), "/tmp/wartungsbericht.docx"],
               capture_output=True, timeout=120)

# ---------- Gescanntes PDF (nur Bild, braucht OCR) ----------
subprocess.run(["pdftoppm", "-r", "200", "-f", "1", "-l", "1", "-png", str(OUT / "wartungsbericht.pdf"), "/tmp/scan"], check=True)
scan = sorted(Path("/tmp").glob("scan*.png"))[0]
im = Image.open(scan).convert("L").rotate(0.7, expand=True, fillcolor=255)  # leicht schief wie echter Scan
im.convert("RGB").save(OUT / "scan_wartungsbericht.pdf", resolution=200)
im.resize((im.width * 3 // 4, im.height * 3 // 4)).save(OUT / "scan_seite.png", optimize=True)

# ---------- Altformate .doc/.xls/.ppt ----------
for src, fmt in [("angebot.docx", "doc"), ("kundenliste.xlsx", "xls"), ("projektstatus.pptx", "ppt")]:
    subprocess.run(["soffice", "--headless", "--convert-to", fmt, "--outdir", str(OUT), str(OUT / src)],
                   capture_output=True, timeout=120)

# ---------- E-Mail, CSV, HTML ----------
(OUT / "anfrage.eml").write_text(
    "From: Erika Beispiel <erika@example.com>\nTo: service@example.com\nSubject: Anfrage Wartungsvertrag\n"
    "Date: Tue, 01 Dec 2026 09:30:00 +0100\nMIME-Version: 1.0\nContent-Type: text/plain; charset=utf-8\n\n"
    "Guten Tag,\nbitte senden Sie uns ein Angebot für den Wartungsvertrag der Pumpenstation 3.\nViele Grüße\nErika Beispiel\n",
    encoding="utf-8")
(OUT / "messwerte.csv").write_text("Aggregat;Vibration;Temperatur\nP-301;7,8;64\nP-302;2,1;51\nL-310;3,4;47\n", encoding="utf-8")
(OUT / "seite.html").write_text("<!DOCTYPE html><html><body><h1>Servicezeiten</h1><p>Montag bis Freitag 8 bis 18 Uhr.</p>"
                                "<ul><li>Hotline</li><li>E-Mail</li></ul></body></html>", encoding="utf-8")
print(sorted(os.listdir(OUT)))
