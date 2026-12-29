# Citavi Bridge v1.4.1 für Claude Code und Claude Desktop

> **Inoffizielle Erweiterung** · Citavi Bridge ist ein unabhängiges Projekt ohne Partnerschaft, offizielle Unterstützung oder Empfehlung durch Lumivero, den Hersteller von Citavi.

Das MCP-Kit enthält die Brücke `bruecke-10.1-v1.4.1` und verwendet das Planformat `10.1-rc15`.

Die [PDF-Freigabe](docs/ZUGRIFF.md) ist zu Beginn jeder Sitzung ausgeschaltet.
[Agenteninstallation](AGENTS.md) · [Werkzeugkatalog](docs/WERKZEUGE.md) · [Sicherung](docs/WIEDERAUFBAU.md)

Mit modularen Toolsets (`CITAVI_MCP_TOOLSETS`), lokalem Offline-SQLite-FTS5-/Semantik-Index,
PDF-Text-/Suchzugriff und optional geprüftem Schreiben mit Plan, Sicherung und Freigabe auf Windows mit Citavi 7
und uv-verwaltetem Python 3.12. Keine Projektdateien oder Cloud-Anmeldedaten werden im Paket mitgeliefert.

[Schnellstart mit Projektauswahl](docs/KI-EINRICHTUNG.md)

## Welchen Ordner brauche ich?

| Vorhaben | Ordner im ZIP | Wirkung |
| --- | --- | --- |
| Lokale Literatur prüfen | `LocalReadOnly` | Nur Lesen in der geöffneten lokalen Datei. |
| Lokal bearbeiten | `LocalWrites` | **Experimentell.** Bearbeitet die ausgewählte lokale Datei. Verwende dafür nur eine Kopie, weil der Praxistest mit einer echten `.ctv6` noch aussteht. |
| Cloud-Literatur prüfen | `readonly` | Nur Lesen im geöffneten Cloud-Projekt. |
| In der Cloud üben | `CloudTestWrites` | Ein separates Projekt muss schon bestehen, etwa `CitaviBridgeTest-Mietrecht`. Der Anfang `CitaviBridgeTest-` ist Pflicht. Änderungen werden wirklich synchronisiert. |
| Cloud-Original bearbeiten | `CloudOriginalWrites` | Änderungen betreffen dein echtes Cloud-Projekt. Erst nach dem Test einsetzen. |

Der Assistent richtet immer eine Leseverbindung ein. Die lokale Projektdatei muss auf einer festen lokalen Festplatte liegen, ausserhalb der Verbindungsordner, von Netzlaufwerken und von synchronisierten Verzeichnissen. Bewahre Sicherungen separat auf. `LocalTest` bleibt technischen Tests vorbehalten.

## Empfohlener Start über das Add-on

Wähle **Extras → Citavi Bridge verbinden…**. Folge der [Anleitung](docs/KI-EINRICHTUNG.md). Die nachfolgenden Schritte betreffen den Ausweichweg.

## Einrichtung und Update für Makro und Agent

Das Paket `citavi-bridge-mcp-1.4.1.mcpb` aktualisiert die Erweiterung und das mitgelieferte Makro.
Für eine geführte Einrichtung per KI-Assistent siehe `docs/KI-EINRICHTUNG.md`.
Nach einem Update das alte Brückenfenster schließen, im bisherigen
Verbindungsordner `setup_update` ausführen und die aktualisierte
`Citavi-Verbinden.cs` in Citavi neu öffnen und starten. Die Erweiterung
muss dafür nicht neu gestartet werden. Nach einem abgewiesenen Schreibversuch
zuerst Zustand und Journal prüfen, dann einen neuen Plan vorbereiten.

Voraussetzungen: Windows, Citavi 7 mit passendem SDK, `uv` (verwaltet Python 3.12 ueber
`--python-preference only-managed`) und gewuenschter Claude-Client. uv einmalig mit
`winget install --id astral-sh.uv -e` installieren. Node.js bringt Claude Desktop selbst mit.

```powershell
# Neue private Verbindung anlegen (ausserhalb des Paketordners; bridge-data <= 130 UTF-16-Zeichen):
uv run --locked --python 3.12 --python-preference only-managed --project . python -B setup.py initialize `
  --connection-dir C:\CitaviPrivat --cloud-id EXAKTE_CLOUD_ID --project-name "Exakter Projektname" --uv "C:\Pfad\uv.exe"

# Bestehende Verbindung nach einem Kit-Update aktualisieren (WAL-Transaktion mit setup-transaction.json
# ueber beide Python-3.12-Umgebungen und alle Verbindungsdateien inkl. Workspace/CLAUDE.md; bei Fehler oder
# Prozessabbruch blockiert host_adapter fail-closed und setup.py update/recover stellt sauber wieder her):
uv run --locked --python 3.12 --python-preference only-managed --project . python -B setup.py update `
  --connection-dir C:\CitaviPrivat
```

- `--claude` ist optional; `setup.py` bevorzugt automatisch den nativen Pfad `~\.local\bin\claude.exe`.
- `initialize` und `update` blockieren nur bei einer nachweislich laufenden (oder unklaren) Brueckensitzung;
  ein nach Citavi-Absturz verbliebenes Manifest mit totem Prozess blockiert nicht und wird nicht veraendert.
- Ein bestehender Verbindungsordner darf nicht auf ein anderes Projekt umgebogen werden.

## Toolsets (`CITAVI_MCP_TOOLSETS`) und Offline-Index

In Claude Desktop das Feld **Werkzeuggruppen (optional)** der Citavi-Erweiterung speichern.
Für `list_references_full` und `check_project` reicht `search,analysis`.
Den Verbindungsordner beibehalten. Die Erweiterung aus- und wieder einschalten.
Falls der laufende Chat noch die alte Liste zeigt, die Werkzeugliste des Servers
(z. B. `remote-devices`) ausdrücklich neu laden oder einen neuen Chat öffnen.
Die vier Setup-Werkzeuge bleiben immer in der Liste. Ein Neustart ist nur nach
einer Änderung der Werkzeuggruppen nötig, nicht nach Einrichtung oder Update.

`bridge_status` nennt die MCP-Adapterversion unter `control.adapter_code.version`.
Der zugehörige SHA-256 fasst die Python-Module zusammen. Das gesamte MCPB-Archiv
hat einen eigenen Hash. Die Versionsnummer der Citavi-Makrobrücke wird separat geführt.
Bei `cloud-sdk-cache` ist `remoteVerified=false` erwartbar. Auch ein frischer
Index mit `refresh=true` liest den lokalen SDK-Stand. Für einen unabhängigen
Abgleich ausgewählte Daten nach der Synchronisierung in Citavi Web prüfen.

- **Standard (ungesetzt):** Nur `core` (5 lesende Basis-Werkzeuge: `bridge_status`, `list_references`, `get_field`, `export_snapshot`, `plan_word_chapters`).
- **Vollstaendig lesend:** `CITAVI_MCP_TOOLSETS=all-readonly` (oder `all`) aktiviert ausschliesslich `core,search,knowledge,analysis,pdf,semantic` – niemals `write` (weitergereicht durch `desktop/launch.cjs`).
- **Offline-Index (Schema-Version 5):** `sync_index` baut `<Verbindungsordner>\Index\citavi-index.sqlite3` atomar aus einem frischen Projekt-Snapshot (inkl. `KnowledgeItemCategories`-Positionszusatz `Kategorie-ID:Position` und einheitlicher Unicode-/FTS5-Normalisierung). Anschliessend funktionieren `index_status`, `search_references`, `get_reference_detail`, `export_bibtex`, `export_csl_json`, `search_knowledge_items`, `list_categories_tree(source="index")`, `list_uncategorized`, `audit_citation_readiness`, `find_duplicates(source="index")`, `check_citability` und `semantic_search` auch bei geschlossenem Citavi-Makro. Bei fehlendem Index oder älterem Schema synchronisieren `check_project` und `list_references_full` automatisch. Für andere Offline-Abfragen zuerst `sync_index` aufrufen.
- **Doppelt gesicherter Schreibmodus (optional):** Schreibwerkzeuge (`make_change`, `prepare_change`, `prepare_remove_attachment`, `run_pdf_import_batch`, `apply_write_plan`, `save_project`, `rebaseline_write_state` und die übrigen der Gruppe `write`) stehen in der Liste, wenn das explizite Token `write` in `CITAVI_MCP_TOOLSETS` gesetzt ist (z. B. `all-readonly,write`), und arbeiten nur, wenn **zusätzlich** ein freigegebener Schreibmodus (`CloudTestWrites`, `CloudOriginalWrites` oder für eine Projektkopie das experimentelle `LocalWrites`, jeweils mit `read_only=false`) in `machine.json` konfiguriert ist. Änderungen erfordern SHA-256-Planbindung, `<24h`-Archivbeleg, manuelle Checkbox und `save_project`. `make_change` führt Planen, Anwenden und Speichern in einem Aufruf aus. **Hinweis PDF-Upload:** Plaene mit PDF-Upload tragen `sdk_save_during_apply=true`, da die Bruecke bereits waehrend `apply_write_plan` interne SDK-Saves ausfuehrt; `apply_write_plan` weist `sdk_upload_save_count`, `upload_outcome`, `requires_final_save`, Verifikationsumfang (`diff_verified`, `highlight_diff_verified`, `verification_scope`) und `native_request_id` (fuer die Operation `undo`) getrennt aus (`remoteVerified=false`). (`LocalTest` ist fuer geplante MCP-Schreibvorgaenge deaktiviert.)

## Betrieb in Claude Desktop und Claude Code

1. **Claude Desktop (`.mcpb` mit geführtem Setup – ohne Dateien zu kopieren):**
   Die per `tools/build.py` erzeugte `.mcpb`-Datei in Claude Desktop installieren und einen kurzen
   privaten Ordner wählen (z. B. `C:\CitaviPrivat`, darf komplett leer sein). Optional `toolsets`
   (leer = 9 Werkzeuge, `all-readonly` = 42 zum Lesen, `all-readonly,write` = 53 mit Schreiben)
   und optional `uv_path` setzen (`desktop/launch.cjs` findet `uv.exe` sonst automatisch im `PATH`).
   Auf einem leeren Ordner führt Claude durch die Einrichtung (`setup_status`, `setup_initialize`, `setup_update`,
   `setup_rebind`); die übrigen Werkzeuge stehen schon in der Liste und antworten bis dahin `setup-required`. Claude übernimmt die Projektauswahl mit `use_selection=true` oder fragt nach Name und lokaler .ctv6-Datei bzw. Cloud-ID und Modus, legt `machine.json`, `Citavi-Verbinden.cs` und `Python-Umgebung` direkt
   im gewählten Ordner an und zeigt den fertigen Pfad zu `Citavi-Verbinden.cs`. Danach sind alle
   konfigurierten Citavi-Werkzeuge im selben Chat benutzbar.
2. **Server startet immer:** Claude Desktop und `Start-Claude-Code.cmd` koennen gestartet werden, bevor
   das Citavi-Makro laeuft. Ohne aktive Sitzung liefern Live-Werkzeuge `no-active-bridge-session` mit
   deutschem Hinweis; Offline-Index-Werkzeuge funktionieren weiterhin gegen den letzten Snapshot-Index.
3. **Citavi verbinden** – Nur das konfigurierte Projekt in Citavi 7 öffnen und
   [eine Startvariante wählen](docs/KI-EINRICHTUNG.md#empfohlen-für-citavi-75-unter-windows).
   Auf **Verbunden** im Fenster warten. Bei **Lesen** steht dann **Bereit**.
4. **Automatische Sitzungsuebernahme:** Nach dem Schliessen des Brueckenfensters oder nach einem
   Citavi-Absturz und erneutem Start der Brücke übernimmt der laufende MCP-Server
   die neue Sitzung **desselben** konfigurierten Projekts atomar (`session_changed: true`). Solange
   eine Sitzung `open` oder `unknown` ist, wird niemals gewechselt (`other-session-active`).

## Ablageorte und Grenzen

- **Protokolle:** Client-Audit unter `Logs/Clients/<uuid>/audit.ndjson`, Start-Belege unter `Logs/`,
  lokaler Suchindex unter `Index/citavi-index.sqlite3`, Werkzeugausgaben unter `Sessions/<Sitzung>/Outputs/`.
- **Cloud-Beobachtung:** `remoteVerified=false` (SDK-Cache). Kein automatischer Retry
  veroeffentlichter Auftraege, strikte `control`/`data`-Trennung.
