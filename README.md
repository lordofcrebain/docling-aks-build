# doc2json

Wandelt Kundendokumente in ein kompaktes, KI-freundliches JSON um. Grundlage ist [Docling](https://github.com/docling-project/docling) (MIT), betrieben auf **Azure Container Apps**.

- **Formate:** PDF (digital und gescannt), Word (.docx, .doc, .rtf, .odt), Excel (.xlsx, .xls, .ods, .csv), PowerPoint (.pptx, .ppt, .odp), E-Mail (.eml, .msg), HTML, Markdown/Text, Bilder (PNG, JPEG, TIFF)
- **Formaterkennung am Inhalt:** Dateiendung egal, auch ohne Endung oder falsch benannt
- **Struktur bleibt erhalten:** Überschriften mit Ebene und Pfad, Listen, Tabellen (inkl. verbundener Zellen), Kopf- und Fußzeilen, Sprechernotizen, Diagrammdaten, Seitenzahlen und Koordinaten bei PDFs, Blatt und Zellbereich bei Excel
- **Drei Wege hinein:** REST-API (synchron oder als Job), Drop-Ordner in Blob Storage, Kommandozeile
- **Offline-fähig:** Modelle sind im Image, zur Laufzeit gibt es keine Zugriffe auf Hugging Face oder andere externe Dienste

## Architektur

```mermaid
flowchart LR
  C[Client / Pipeline] -- "POST /v1/convert (bis 240 s)" --> API
  C -- "POST /v1/jobs" --> API
  subgraph ACA[Azure Container Apps]
    API[Container App<br/>doc2json-api]
    JOB[Container Apps Job<br/>doc2json-worker]
  end
  API -- Upload --> IN[(Blob doc2json-in)]
  P[ADF / Fabric / Logic Apps / SFTP] -- Datei ablegen --> IN
  IN -- BlobCreated --> EG[Event Grid] --> Q[(Storage Queue)]
  Q -- KEDA-Trigger --> JOB
  JOB -- "datei.json / datei.error.json" --> OUT[(Blob doc2json-out)]
  API -- Status/Ergebnis --> OUT
```

Warum zwei Wege: Der Ingress von Container Apps beendet HTTP-Anfragen nach 240 Sekunden. Kleine und mittlere Dokumente gehen synchron über `/v1/convert`. Große PDFs (viele Seiten, OCR) laufen über Blob Storage und den Job, der bis zu einer Stunde pro Dokument rechnen darf.

Alle Azure-Zugriffe laufen über eine benutzerzugewiesene Managed Identity. Der Storage Account hat Shared Keys deaktiviert.

## Ausgabeformat

Vollständiges Beispiel: [docs/beispiel-angebot.json](docs/beispiel-angebot.json). Das JSON Schema liegt in [docs/schema.json](docs/schema.json) und wird auch unter `GET /v1/schema` ausgeliefert.

```jsonc
{
  "schema_version": "1.0",
  "source":   { "filename": "angebot.docx", "format": "docx", "family": "word", "sha256": "…", "size_bytes": 40021 },
  "metadata": { "title": "Angebot KI-Workshop", "author": "Max Mustermann", "created": "…" },
  "summary":  { "blocks": 18, "headings": 6, "tables": 1, "pictures": 1, "characters": 518 },
  "outline":  [ { "block_id": "b2", "text": "1 Ausgangslage", "level": 1 } ],
  "blocks": [   // Lesereihenfolge, jeder Block kennt seinen Überschriftenpfad
    { "id": "b6", "type": "list_item", "text": "Use-Case-Ideation mit Fachbereichen",
      "section_path": ["Angebot KI-Workshop", "2 Leistungsumfang", "2.1 Workshop-Module"],
      "list": { "ordered": false, "depth": 0 } },
    { "id": "b14", "type": "table", "table_id": "t1", "section_path": ["Angebot KI-Workshop", "3 Kosten"] }
  ],
  "tables": [
    { "id": "t1", "columns": ["Position", "Leistung", "Personentage", "Betrag (EUR)"],
      "rows": [["1", "Vorbereitung", "1,5", "2.100,00"], ["Summe netto", "Summe netto", "Summe netto", "6.300,00"]],
      "merged_cells": [{ "row": 4, "col": 0, "col_span": 3, "row_span": 1, "text": "Summe netto" }],
      "markdown": "| Position | …" }
  ],
  "pictures": [ { "id": "p1", "classification": "bar_chart", "chart_data": { "columns": ["", "Anrufe"], "rows": [["Nov", "1610"]] } } ],
  "markdown": "# Angebot KI-Workshop …",
  "chunks": [ { "id": "c4", "text": "Angebot KI-Workshop\n3 Kosten\n| Position | …", "headings": ["…"], "block_ids": ["b14", "b15"], "token_estimate": 152 } ],
  "processing": { "engine": "docling", "engine_version": "2.156.0", "status": "success", "ocr": "auto", "duration_ms": 744, "warnings": [] }
}
```

| Feld | Inhalt |
|---|---|
| `blocks[].type` | `title`, `heading`, `paragraph`, `list_item`, `table`, `picture`, `caption`, `footnote`, `page_header`, `page_footer`, `note` (Sprechernotiz), `code`, `formula`, `checkbox`, `toc`, `reference` |
| Ort im Dokument | PDF und Scan: `page`, `bbox` (PDF-Punkte, Ursprung oben links). PowerPoint: `slide`. Excel: `sheet`, `cell_range` |
| `tables[]` | `columns` (Kopfzeile), `rows` (Datenzeilen, verbundene Zellen wiederholt), `merged_cells`, `header_source` (`document`, `heuristic` oder `none`), `markdown` |
| `chunks[]` | Abschnittstreue Stücke für RAG, Überschriftenpfad vorangestellt, Tabellen als Markdown mit wiederholter Kopfzeile. Größe über `chunk_max_tokens` (Schätzung: 3,5 Zeichen pro Token) |
| `docling` | Optional (`include_docling=true`): das vollständige, verlustfreie DoclingDocument |

## API

Authentifizierung über den Header `X-API-Key`. Interaktive Doku unter `/docs`.

```bash
# synchron
curl -H "X-API-Key: $KEY" -F "file=@Angebot.docx" "$API/v1/convert" > angebot.json

# Optionen: Scan erzwingen, ohne Markdown, kleinere Chunks
curl -H "X-API-Key: $KEY" -F "file=@scan.pdf" "$API/v1/convert?ocr=force&markdown=false&chunk_max_tokens=300"

# asynchron für große Dateien
curl -H "X-API-Key: $KEY" -F "file=@Handbuch.pdf" "$API/v1/jobs"          # -> {"job_id": "…", "status_url": "/v1/jobs/…"}
curl -H "X-API-Key: $KEY" "$API/v1/jobs/<job_id>?result=true"              # queued | succeeded (+ result) | failed
```

| Endpunkt | Zweck |
|---|---|
| `POST /v1/convert` | Datei hochladen, JSON zurück. Parameter: `markdown`, `chunks`, `chunk_max_tokens`, `ocr` (`auto`, `force`, `off`), `include_docling` |
| `POST /v1/jobs`, `GET /v1/jobs/{id}` | Asynchron über Blob Storage und Worker, gleiche Parameter |
| `GET /v1/formats` | Unterstützte Formate |
| `GET /v1/schema` | JSON Schema der Ausgabe |
| `GET /healthz`, `GET /readyz` | Lebend bzw. Modelle geladen |

Fehler: `401` Schlüssel fehlt, `413` zu groß, `415` Format nicht unterstützt (auch passwortgeschützte Office-Dateien), `422` Konvertierung fehlgeschlagen, `503` alle Plätze belegt (mit `Retry-After`).

## In bestehende Pipelines einbinden

**Drop-Ordner (empfohlen für Batch und große Dateien):** Datei in den Container `doc2json-in` schreiben, egal mit welchem Werkzeug (Azure Data Factory, Fabric Pipelines, Logic Apps, AzCopy, SFTP auf Blob). Das Ergebnis erscheint unter demselben Pfad in `doc2json-out`, also `kunde-a/vertrag.pdf` ergibt `kunde-a/vertrag.pdf.json`. Bei Fehlern entsteht `kunde-a/vertrag.pdf.error.json`. Nachgelagerte Schritte können per Event Grid auf neue Dateien in `doc2json-out` reagieren.

Optionen pro Datei als Blob-Metadaten: `doc2json_ocr=force`, `doc2json_chunks=false`, `doc2json_chunk_max_tokens=300`, `doc2json_markdown=false`, `doc2json_include_docling=true`.

```bash
az storage blob upload --auth-mode login --account-name <storage> -c doc2json-in \
  -f scan.pdf -n kunde-a/scan.pdf --metadata doc2json_ocr=force
```

**REST:** jede Pipeline, die HTTP kann (ADF Web Activity, Logic Apps HTTP, Power Automate, Python, n8n).

**Kommandozeile bzw. Python**, z. B. in einem eigenen Container oder Notebook:

```bash
doc2json convert ordner/*.pdf -o ergebnisse/
```

```python
from doc2json.config import Settings
from doc2json.service import Doc2Json, Options
result = Doc2Json(Settings()).convert(open("angebot.docx", "rb").read(), "angebot.docx", Options(chunks=True))
```

## Deployment nach Azure

Voraussetzungen: Azure CLI mit `az login`, Rechte zum Anlegen von Rollenzuweisungen (Owner oder User Access Administrator auf der Ressourcengruppe). Docker ist lokal nicht nötig, das Image wird in der Azure Container Registry gebaut.

```bash
export DOC2JSON_API_KEYS="$(openssl rand -hex 24)"
RG=rg-doc2json LOCATION=germanywestcentral ./scripts/deploy.sh
# weitere Bicep-Parameter anhängen, z. B.:  ./scripts/deploy.sh apiMinReplicas=0 retentionDays=7
python scripts/smoke_test.py https://<api-url> "$DOC2JSON_API_KEYS" tests/fixtures
```

Das Skript arbeitet in drei Schritten: Basis-Infrastruktur, dann Image-Build in der Registry (beim ersten Mal 15 bis 25 Minuten), dann App und Job. Angelegt werden Log Analytics, Managed Identity, Container Registry, Storage Account (Container `doc2json-in` und `doc2json-out`, Queue `doc2json-events`, automatische Löschung nach 30 Tagen), Event Grid System Topic, Container-Apps-Umgebung, Container App `doc2json-api` und Container Apps Job `doc2json-worker`.

Alternativ über GitHub Actions: Workflow **Deploy nach Azure Container Apps** manuell starten. Vorher die Secrets `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID` (Federated Credential, kein Passwort) und `DOC2JSON_API_KEYS` hinterlegen sowie ein Environment `azure` anlegen.

Hinweise:
- Falls ACR Tasks in der Subscription nicht verfügbar ist, das Image lokal bauen und pushen: `az acr login -n <acr> && docker build -t <acr>.azurecr.io/doc2json:<tag> . && docker push …`, danach Schritt 3 aus `deploy.sh` ausführen.
- Schlägt beim allerersten Deployment die Event-Grid-Subscription fehl, ist meist die frische Rollenzuweisung noch nicht verteilt. Einfach `deploy.sh` erneut starten.

### Wichtige Bicep-Parameter (`infra/main.bicep`)

| Parameter | Standard | Bedeutung |
|---|---|---|
| `cpu`, `memory` | `4.0`, `8Gi` | Pro Replica. Mehr erlaubt das Consumption-Profil nicht. Für größere Maschinen ein Dedicated Workload Profile ergänzen |
| `apiMinReplicas` | `1` | Hält eine Instanz warm. `0` spart Kosten, dann dauert der erste Aufruf wegen des großen Images und der Modelle mehrere Minuten |
| `apiMaxReplicas` | `5` | Skalierung über parallele HTTP-Anfragen (1 Konvertierung je Replica) |
| `workerMaxExecutions` | `10` | Parallele Worker für den Drop-Ordner |
| `ocrLang` | `deu,eng` | Tesseract-Sprachen |
| `retentionDays` | `30` | Automatisches Löschen in beiden Containern, `0` = behalten |
| `allowedIpRanges` | leer | IP-Allowlist für die API (CIDR) |

## Konfiguration (Umgebungsvariablen)

| Variable | Standard | Bedeutung |
|---|---|---|
| `DOC2JSON_API_KEYS` | leer | Kommagetrennt. Leer = keine Authentifizierung (nur lokal!) |
| `DOC2JSON_MAX_FILE_MB` | `100` | Maximale Dateigröße |
| `DOC2JSON_MAX_PAGES` | `1000` | Maximale PDF-Seitenzahl |
| `DOC2JSON_DOCUMENT_TIMEOUT` | `200` | Zeitbudget je Dokument in Sekunden (API 200, Worker 3000) |
| `DOC2JSON_MAX_CONCURRENT` | `1` | Parallele Konvertierungen je Replica |
| `DOC2JSON_OCR_ENGINE` | `tesseract` | `tesseract`, `rapidocr` oder `easyocr` |
| `DOC2JSON_OCR_LANG` | `deu,eng` | OCR-Sprachen |
| `DOC2JSON_TABLE_MODE` | `accurate` | `accurate` oder `fast` (Tabellenerkennung in PDFs) |
| `DOC2JSON_CHUNK_MAX_TOKENS` | `512` | Standard-Chunkgröße |
| `DOC2JSON_BLOB_ACCOUNT_URL`, `DOC2JSON_QUEUE_ACCOUNT_URL` | leer | Für Jobs und Worker, setzt Bicep |

## Lokal entwickeln und testen

```bash
docker compose up --build            # API auf http://localhost:8000/docs, Schlüssel: local-dev-key

python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest                               # PDF-/Scan-Tests laufen nur mit Modellen (DOCLING_ARTIFACTS_PATH)
docling-tools models download -o ~/docling-models && DOCLING_ARTIFACTS_PATH=~/docling-models pytest
```

Die CI (`.github/workflows/ci.yml`) baut bei jedem Push das Image, führt alle Tests im Container aus (inklusive PDF und Scan), startet die API und prüft alle Testdokumente per HTTP. Das Ergebnis steht als Tabelle in der Zusammenfassung des Workflow-Laufs. Auf `main` wird das Image zusätzlich nach `ghcr.io/<owner>/doc2json` gepusht.

Die Testdokumente in `tests/fixtures` sind synthetisch und werden mit `tests/fixtures/make_fixtures.py` erzeugt.

## Grenzen

- Bilder werden erkannt, klassifiziert und als Block geführt, aber nicht beschrieben. Docling kann Bildbeschreibungen über ein Vision-Modell erzeugen, das ist hier bewusst aus (Kosten, Datenabfluss).
- Sprechernotizen stehen in `blocks`, nicht in `chunks`.
- Passwortgeschützte Office-Dateien werden mit 415 abgelehnt.
- `token_estimate` ist eine Schätzung. Für exakte Tokenzahlen das Embedding-Modell nachgelagert zählen lassen.
- Das Repository ist öffentlich: keine Schlüssel, Kundendaten oder `.env`-Dateien einchecken.
