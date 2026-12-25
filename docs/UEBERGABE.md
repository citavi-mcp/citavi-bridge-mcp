# Citavi Bridge · Übergabe für die Weiterentwicklung

## Einstieg ohne GitHub

Das Paket enthält zwei Git-Bundles mit den vollständigen Quellen, Tests und lokalen Release-Tags. Die Ordner `Release-v…` enthalten nur die fertigen Downloads. Bewahre die Quellen getrennt von echten Projekt- und Verbindungsdaten auf. Zugangsdaten, private Verbindungen, Anhänge, Sitzungsdaten, SDK und Laufzeiten gehören nicht zur Übergabe.

In einem kurzen, leeren lokalen Arbeitsverzeichnis unter Windows liegen beide `.bundle`-Dateien und `QUELLEN.sha256`. In PowerShell zuerst die Prüfsummen mit der vertrauenswürdigen Übergabe abgleichen und dann klonen.

```powershell
Get-FileHash -Algorithm SHA256 .\*.bundle
Get-Content .\QUELLEN.sha256
git clone .\citavi-file-bridge.bundle citavi-file-bridge
git clone .\citavi-bridge-mcp.bundle citavi-bridge-mcp
git -C citavi-file-bridge checkout --detach bruecke-10.1-v1.3.1
git -C citavi-bridge-mcp checkout --detach v1.3.1
```

Für die Arbeit einen eigenen Branch in beiden Klonen anlegen. Der Remote eines Bundle-Klons ist eine lokale Datei. Vor einer Veröffentlichung das GitHub-Ziel und die Freigabe für die konkreten Commits prüfen.

## Aufbau und Prüfkette

| Wo | Zuständigkeit |
| --- | --- |
| `citavi-file-bridge/src/CitaviBridge.cs.in` | Fenster, Sitzung, dateibasierter Transport, Projektbindung und Freigaben. Sieben weitere Module ergänzen die Vorlage. `src/core-version.json` enthält alle acht SHA-256-Werte. |
| `src/WritePlans.cs` | Planform, Hash, Sicherungsnachweis, Vorher/Nachher-Vergleich, Rücknahme und Speichergrenzen. Fachmodule verwalten Personen, Beziehungen, Felder, Wissenselemente und Anhänge. |
| `citavi-bridge-mcp/src/citavi_bridge_mcp` | `server.py` registriert Tools und prüft Argumente. `client.py` liest, `write_proposals.py` erstellt Vorschläge, `write_transport.py` prüft die Antworten. `index.py` verwaltet Metadaten, `pdf_index.py` den freigabepflichtigen Volltext. |
| `host_adapter.py`, `setup.py`, `desktop/` | Bindung an eine Verbindung, Einrichtung, Start per stdio und Erweiterung für Claude Desktop. |
| `distribution/` | `build_packages.py` prüft den MCPB-Pin, erzeugt Makros und kompiliert das Add-on. Je ZIP gibt es fünf Betriebsarten. |

Die Brücke läuft in Citavi für Windows. Der MCP-Host sendet je Anfrage eine Datei in den aktuellen Sitzungsordner. Projekt, Sitzung und Auftrag müssen auf beiden Seiten übereinstimmen. Das Projekt bleibt in Citavi. Ein lokaler Snapshot kann älter sein und bestätigt keinen Speichervorgang.

## Bauen und testen

Die Referenzumgebung verwendet Citavi 7.5.0.3, Windows PowerShell 5.1, PowerShell 7.7, Roslyn 5.9, Git, Node, uv und verwaltetes CPython 3.12.15. Bei leeren Caches werden Netzwerkzugriff und die im Lockfile festgelegten Pakete benötigt. Die vollständigen Build-Befehle stehen in `citavi-bridge-mcp/docs/WIEDERAUFBAU.md`. Nach dem Klonen oben direkt bei `Set-Location citavi-bridge-mcp` einsetzen. Einen leeren Zielordner verwenden.

Für einen **neuen** Stand zuerst die Versionen, geänderte Modulhashes und C#-Tests aktualisieren. C# lokal committen und taggen. In `config.py` Tag und Commit binden, in beiden Repos Versionsangaben und im MCP-Repo `uv.lock` und Werkzeugdokumentation abgleichen. `tools/build.py --bridge-repo ..\citavi-file-bridge --sync-bridge --output <neue Datei.mcpb>` übernimmt die eingebettete Brücke und erzeugt Herkunft und Manifeste. Die Vorlage im Adapter nie separat ändern. Erst nach Prüfung den neuen MCPB-Hash als `PIN` im Paketbauer eintragen. Anschliessend paketieren, testen, MCP-Commit und Tag erstellen und `verify_release.py` ausführen. Bei Änderungen im Kit den Build wiederholen. Veröffentlichte Tags nicht verschieben.

Aus dem Ordner mit beiden Klonen nach `uv sync` und Paketbau ausführen. Für die PowerShell-Skripte eine frische Windows PowerShell 5.1 mit kurzen temporären Pfaden verwenden. Bei einem Fehler anhalten und den ersten fehlgeschlagenen Test isolieren.

```powershell
Set-Location citavi-file-bridge
$py = (Resolve-Path ..\citavi-bridge-mcp\.venv\Scripts\python.exe).Path
powershell.exe -NoProfile -ExecutionPolicy Bypass -File tests\Independence.Tests.ps1
powershell.exe -NoProfile -ExecutionPolicy Bypass -File tests\Compilation.Tests.ps1
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts\Test-Bridge.ps1 -C5Only -Parallel
& $py -B -m unittest discover -s tests
& $py -B tools/pruefe_privatdaten.py
Set-Location ..\citavi-bridge-mcp
uv lock --check --offline
& $py -B -m unittest discover -s tests
& $py -B desktop/test_desktop.py
node desktop/test_launch.cjs
& $py -B tools/document_tools.py --check
& $py -B tools/pruefe_privatdaten.py
& $py -B distribution/verify_release.py ..\citavi-file-bridge ..\Release-v1.3.1
```

Für optionale uv-Tests `CITAVI_TEST_UV` auf uv und `CITAVI_TEST_UV_CACHE` auf einen vorbereiteten Testcache setzen. `UV_TOOL_DIR` und `UV_TOOL_BIN_DIR` nur auf separate Testordner richten. Übersprungene Tests ausweisen. Die Tests verwenden künstliche Daten. Ein echtes Projekt ist dafür unnötig.

## Update und Rückkehr

1. `bridge_status` und offene Schreibvorgänge prüfen. Eine ausstehende Speicherung oder einen unklaren Auftrag im bisherigen Stand klären. Verbindung und Projekt getrennt sichern. Brücke, Citavi und den KI-Host schliessen.
2. Die vollständige bisherige Kombination aus Erweiterung, Makro oder Add-on, Konfiguration und Sicherheitsdaten aufbewahren. SHA-256 der neuen Downloads abgleichen. [Einrichtung](KI-EINRICHTUNG.md) ausführen. Für eine Agenteninstallation beschreibt [AGENTS.md](../AGENTS.md) die Aktionen `CheckUpdate` und `AutoUpdate` für stabile GitHub-Releases. Lokale Kandidaten manuell installieren.
3. Genau einen Startweg wählen. Mit `bridge_status` Version, Projekt, Modus und ausgeschaltete Freigaben kontrollieren. Erst lesend testen. Bei Versionsfehler beide Komponenten auf dieselbe Version bringen.
4. Für die Rückkehr zuerst offene Vorgänge klären, Host und Citavi beenden, die zusammengehörigen Vorgängerpakete wieder installieren und die frühere Konfiguration prüfen. Kein altes Sicherheitsverzeichnis über neuere Journale kopieren. Bei inkompatiblem Zustand nur lesend in einer separaten Verbindung arbeiten und die bisherigen Belege behalten. Ein Versionswechsel macht keine Projektänderung rückgängig.

## Schreibablauf und Sperren

- `bridge_status` und `compare_write_state` prüfen. Änderungen erledigt `make_change` samt Anwenden und Speichern. Soll ein Plan zuerst nur gezeigt werden, beginnt er mit `prepare_change`. Namen wie `prepare_undo` in diesem Dokument sind Operationen von `make_change` und `prepare_change` und als eigener Aufruf weiterhin gültig. Projekt, IDs, Felder und erwartete Ausgangswerte kontrollieren. Für Schreibzugriff sind passender Modus, Werkzeuggruppe `write` und die manuelle Schreibfreigabe nötig. Für automatische Archive und PDF-Inhalte ist die PDF-Freigabe separat erforderlich.
- `apply_write_plan` erhält `plan_path` und `expected_plan_sha256`. Sicherungsnachweis und Archivanker prüfen lassen. Die tatsächliche Änderung wird mit dem Plan verglichen. Bei ausdrücklich verlangtem Speichern `save_project` mit genau dem Hash des ausstehenden Plans aufrufen. `sdk_dirty=false` ist keine Speicherbestätigung. Danach den Stand vergleichen.
- Bei `failed-or-unknown`, Timeout oder Drift den Auftrag nie blind wiederholen. Freigabe ausschalten, Plan, Antwort, Journal und Sicherung aufbewahren. In Citavi und mit `compare_write_state` abgleichen, welche Änderungen stehen geblieben sind. Erst wenn die Ursache geklärt und der gewünschte Stand gesichert ist, mit manueller Freigabe und geprüftem Archiv `rebaseline_write_state` verwenden. `clear_permanent_save_block=true` nur nach Prüfung der Ursache und der Sicherung bei einer ausdrücklich aufzuhebenden Dauersperre. Keine Sperrdatei von Hand löschen.
- Für unterstützte Rücknahmen den Aufruf aus `data.undo` der ursprünglichen Antwort verwenden. Fehlt diese Angabe, `prepare_undo` mit der ursprünglichen Auftrags-ID und der passenden Undo-Operation aufrufen. Danach das Ergebnis prüfen. Bei ungeklärter Rücknahme keinen Neuabgleich erzwingen. Archive nur getrennt wiederherstellen und vergleichen. Keine Titel löschen oder zusammenführen. Word-Felder hängen an den IDs.

## Grenzen und offene Nachweise

Die Praxistests für Speichern, Schliessen, Wiederöffnen und Undo einer echten lokalen `.ctv6` sowie Cloud-Synchronisation bleiben offen. Die SDK-Cache-Grösse ist kein Servernachweis. Der PDF-Index liegt lokal im Klartext und enthält nur verfügbare Seiten. [Zugriff](ZUGRIFF.md) erklärt Offline-Freigabe und Widerruf. OCR wird nicht ausgeführt. Als nächste unabhängige Prüfung alle lokalen Stände in frischen Klonen mit synthetischen Daten gegenprüfen. Bis dahin bleiben sie lokale Kandidaten.

## Wartung ab 0.13.0

- Nach einem erfolgreichen archivgeprüften Neuabgleich bei sauberem Projekt läuft eine einmalige Altbestandsprüfung. `retired_legacy_exports` zählt die entfernten Dateien. Die reguläre Aufbewahrung beträgt 48 Stunden. Erfasst werden eindeutig geschlossene, projektgleiche Sitzungen der 0.0–0.6-Reihen mit gültigem Manifest sowie belegte fehlgeschlagene Apply-Aufträge aus 0.7.0. Unklare Identität, fehlende Antworten, ausstehende Speicherung und Dauersperren schützen den Bestand. Journale, Pläne und Sicherungen bleiben erhalten. Bei einem Dateizugriffsfehler bleibt die Bereinigung offen. Beim nächsten erfolgreichen, archivgeprüften Neuabgleich prüft die Brücke Alter, Zuordnung, laufende Aufträge und Sperren erneut. Nur ein offener Dateigriff auf `legacy-exports-….lock` sperrt einen parallelen Durchlauf. Die abschliessende Markierung `legacy-exports-….done` verhindert Wiederholung. Vorhandene Markierungen bleiben erhalten.
- `Thesis` und `NewspaperArticle` sind auch für Neuanlagen zugelassen. Vorher Dubletten prüfen. Der bestehende Titel behält beim Anhängen über `existing_id` seine ID.
- `list_word_placeholders` liefert standardmässig 100 Felder. `total` zählt nach Filterung, `placeholder_count` vor Filterung, `returned` die aktuelle Seite. `footnote_id` ist die interne Zeichenfolge aus Word. `footnote_number` ist die dezimale Nummer gemäss Ankerreihenfolge und Startwert. Die Felder einer Fussnote erscheinen in ihrer Dokumentreihenfolge. Für die Nummerierung und Kapitelzuordnung gilt die Ansicht mit angenommenen Änderungen. `ignored_notes` zählt Fuss- und Endnoteneinträge ohne aktiven Anker (`unanchored`) oder mit mehrdeutiger Zuordnung (`ambiguous`). Diese werden aus den Treffern ausgeschlossen. Bei seitenweisem Neustart, Sonderzeichen oder nicht unterstütztem Format bleibt sie leer. Für eine vollständige Liste `offset` um `returned` erhöhen, solange `has_more` wahr ist.
- Bei PDF-Importen stehen `source_bytes` und `citavi_bytes` in `data.attachment` bzw. am Batch-Eintrag. Ab 20 Prozent Abweichung oder bei fehlender Cache-Messung steht dort eine `size_warning`. Der Wert misst den lokalen SDK-Cache. `remoteVerified` bleibt falsch.

## Add-on und Einrichtungsmodus

`Installieren.ps1` im Add-on-Paket enthält die beim Build berechneten Prüfsummen der fünf DLLs. Es benötigt ein vertrauenswürdiges, bereits geprüftes Paket und Schreibrechte für AddOns. Es holt keinen fremden Code nach. Das Add-on lädt die eingebettete Brückenversion. Die Projektauswahl in `tools/Projekt-waehlen.cs` wird in den Verteiler eingebaut. `setup_update` ersetzt nur die Verbindungsdateien und die Laufzeit. Die bereits in Citavi geladene DLL wechselt beim Neustart. Ein Neustart des MCP-Hosts ersetzt den Einrichtungsserver durch den regulären Server.

`bridge_status` meldet `control.write_ready` und `control.next_step`. Die Auskunft erteilt keine Berechtigung. Die letzte Prüfung bleibt unmittelbar vor dem nativen Schreibvorgang in Citavi.

## Optional im Add-on · In Citavi weiterarbeiten

Standardmässig bleibt Citavi während der Verbindung gesperrt. Zum Testen halte im Menü **Extras** beim Klick auf **Citavi Bridge verbinden…** die **Umschalttaste (Shift)** gedrückt. Prüfe, ob im Bestätigungsfenster «Testmodus · In Citavi weiterarbeiten» steht. Die Wahl gilt nur für diesen Start. Öffne zum Ausprobieren ein entbehrliches Testprojekt. Das Makro startet immer im bisherigen Modus.

Im Testmodus kannst du zwischen Aufträgen in Citavi arbeiten. Bei einer Änderung von Hand nach der Planerstellung den alten Plan verwerfen und neu planen. Während des Schreibens und Speicherns sind die Citavi-Fenster gesperrt. Warte die Speicherbestätigung ab, bevor du wieder Änderungen eingibst. Bei einem Konflikt den Stand vergleichen und die Ursache klären. Wechsle das Projekt erst nach dem Beenden der Verbindung. Die Freigaben für Schreiben und PDF-Inhalte bleiben getrennt und sind beim Start aus.

### Technische Prüfung des optionalen Fensters

- `distribution/Entry.cs.in` liest die Umschalttaste einmal beim Menüaufruf. Nur das Add-on mit MainForm kann die asynchrone Variante starten. Erst nach dem Schliessen werden die bestätigte Laufzeit und die Sperre für einen zweiten Start freigegeben.
- `RunSessionAsync` hält Projekt- und Sitzungssperre, Sicherheitszustand, Timer und Fenster über das Warten auf `ShowBeside` hinweg. Der modale Standardpfad arbeitet synchron. Der Timer prüft, ob das erwartete Projekt weiterhin im Vordergrund steht. Die bestehende SDK-Prüfung läuft vor den Operationen und vor der Mutation.
- `PauseEditing` sperrt die aktiven WinForms-Fenster ausser dem Brückenfenster. Bei einem modalen Dialog oder einem weiteren UI-Thread wird der Auftrag abgewiesen. `ResumeEditing` reaktiviert im finally-Block nur die zuvor aktivierten Fenster. Eine neue sichtbare Eingabemaske während des Schreibens bricht die nächste Sicherheitsprüfung ab.
- `BridgeWindow.Tests.ps1` prüft mit echten WinForms-Testfenstern den Lebenszyklus, den Abbruch, den Fokus auf den Schreibzeitraum und das Wiederherstellen des alten Zustands. `C5PlanTests.ManualEditBetweenSteps` prüft manuelle Änderungen vor Apply und vor Save. `distribution/Test-Packages.ps1` prüft, dass weder ein Makro noch der normale Menüaufruf den Testmodus aktivieren.
- Noch offen ist ein beaufsichtigter Durchlauf in der echten Citavi-Oberfläche. Zu prüfen sind Wechsel und Schliessen eines Projekts, mehrere Fenster, native Bearbeitungsdialoge, manuelle Änderungen, Abbruch beim Speichern sowie lokale und Cloud-Projekte. Erst nach dieser Prüfung über einen künftigen Standardbetrieb entscheiden. Für den bisherigen Ablauf beim Start keine Taste halten.

## Stammdaten ab 0.17.1

`prepare_edit_periodicals(items)` erwartet 1 bis 25 Zeitschriften mit `periodical_id`, `expected_name` und mindestens einem Feld aus `name`, `standard_abbreviation`, `user_abbreviation_1`, `user_abbreviation_2`, `issn`, `eissn` und `pagination`. Fehlende Felder bleiben erhalten. Ein leerer Wert löscht eine Abkürzung oder Nummer und setzt die Paginierung auf Unknown. Ein Name muss bleiben. Das SDK bezeichnet Heftzählung mit InFascicles und jahrgangsweise Zählung mit Annually. Die betroffenen Titel stehen in `catalogue_changes`.

`prepare_create_periodical(name, …)` akzeptiert dieselben optionalen Felder. `created_periodical_id` erscheint nach Anwendung. Erst speichern, dann die neue ID zuordnen. Das eigene Undo darf nur eine unveränderte, unbenutzte Anlage entfernen. `prepare_set_person_sex(items)` erwartet 1 bis 25 Einträge mit `person_id`, `expected_name` in der Form des Citavi-Vollnamens und `sex` aus Unknown, Female, Male oder Neutral. Für diese drei Werkzeuge gilt `undo-relations`. Bei `prepare_rename_person(person_id, sex=…)` lassen sich die Namen weglassen. Hier gilt `undo-persons`.

Bei `JournalArticle` und `UnpublishedWork` sind beide Richtungen zugelassen. Die Vorschau weist auf ein ausgeblendetes Zeitschriftenfeld hin. Beim Wechsel erhält die Brücke die vorhandene Verknüpfung. Eine gewünschte andere Zuordnung muss ausdrücklich geplant werden.

## Ergänzung B · 0.18.0

Die Handliste lässt sich in drei Pläne aufteilen. Die Reihenfolge zählt nur innerhalb eines Sammelplans. Jeden Plan separat anwenden und speichern.

1. `prepare_edit_periodicals(items)` für Umbenennungen, Abkürzungen und Paginierung. Bei vielen zugeordneten Titeln die gemeldete Titelgrenze beachten.
2. `prepare_composite_plan(steps)` mit zwei Schritten `create-periodical` (je `name`), einem Schritt `change-reference-type` mit allen vier Einträgen in `items`, danach zweimal `set-reference-periodical` mit `reference_id` und `periodical_from_step` gleich 1 bzw. 2. Im letzten `apply-batch` die Felder mit `edits` setzen. Ergebnis und Reihenfolge der neuen IDs stehen in `created_periodical_ids`. Zum Rückgängigmachen `undo-composite` verwenden.
3. `prepare_set_person_sex(items)` für die drei Personen. Auch `set-person-sex` und `edit-periodicals` sind als Sammelschritt möglich.

Die Abnahme umfasst einen synthetischen Durchgang mit vier Typwechseln, zwei Neuanlagen, zwei Zuordnungen, Jahr, Band und Seitenbereich. Ein erzwungener Abbruch nach Verlags- und Zeitschriftenanlage muss den Anfangsstand wiederherstellen. Keine echten Titel wurden geändert.

- `list_project_entities(kind="periodicals")` liefert auch Abkürzungen, eISSN, Paginierung, Schutz und Titelanzahl. Nach dem Update einmal `sync_index` für Schema 5 aufrufen. Der Index enthält auch `sex` und `isOrganization`.
- `prepare_create_person(last_name="Beispielforum", is_organization=true, abbreviation="BF")` legt eine Körperschaft an. Vorname leer lassen. Für natürliche Personen beide Namen angeben.
- `prepare_field_edit(reference_id, field="Publisher", value="Verlag")` **ersetzt die ganze Verlagsliste**. Ein leerer Wert löst die Zuordnungen. Eindeutige bestehende Verlage werden wiederverwendet. Neue Verlage legt die Brücke bei Bedarf an. Undo stellt die alte Reihenfolge wieder her. Reine Verlagsänderungen nutzen `undo-relations`, gemischte Pläne `undo-composite`. Maximal 50 Feldwerte je Plan, auch mit Verlag. Ein gemischter Feldschritt belegt intern zwei der 15 Sammelschritte. Die Schrittnummer für neue Zeitschriften bezieht sich auf die eingegebene Liste.
- `prepare_import_record(reference_type="Thesis", fields={"Title":"Beispiel","TitleSupplement":"Diss. Test 2025,"}, metadata_only=true)` übernimmt den Zusatz. BibTeX akzeptiert `phdthesis`, `mastersthesis` und `thesis` mit `titlesupplement`. Die direkte Anlage des Typs war schon möglich.

## Ergänzung C · 0.19.0

### Literaturangaben ohne Word prüfen

Mit `get_citation_style` zuerst unter `loaded_styles` einen geladenen Stil suchen. `render_bibliography(reference_ids, style_id)` liefert für 1 bis 50 verschiedene Titel die Literaturangaben in der Reihenfolge der Eingabe. Jeder Eintrag enthält Textabschnitte in `runs`. `italic` markiert Kursivschrift, `small_caps` Kapitälchen. `formats` enthält die übrigen Formatierungen des SDK. Die Vorschau verwendet die Literaturvorlage von Citavi 7.5 für jeden Titel einzeln. Gesamtsortierung, Wiederholungsregeln über mehrere Titel und das Layout eines konkreten Word-Dokuments sind damit nicht geprüft.

Der Stil muss bereits in Citavi geladen sein. Es wird keine Stildatei heruntergeladen oder geöffnet. Das Projekt behält seinen Stil. Meldet Citavi einen Kompilierfehler, liefert `compilation-errors` die im SDK verfügbaren Namen der betroffenen Filter und Bedingungen. Eigene ausführbare Filter und Bedingungen bleiben für den rein lesenden Zugriff gesperrt (`custom-code-disabled`). Solche Stile im Citavi-Stileditor testen.

### Vergleich ohne geänderte Titel

`compare_write_state` wertet umsortierte Personen- und Titelzeilen als gleich. Bei null geänderten Titeln können andere Abschnitte abweichen. `drift.explanation` und `changed_sections` unterscheiden auch Kopfdaten, Abschnittsreihenfolge und unklare Struktur. Eine unvollständige Diagnose ist keine Schreibfreigabe. Die konkrete frühere Sitzung wurde nicht untersucht.

### Word nach einer Änderung

Für das lokal untersuchte Word-Add-in 7.5.0.3 liess sich in den öffentlichen Typen der Add-in- und Interop-Bibliotheken kein dokumentierter externer Aufruf für beide Befehle nachweisen. Die Methode `RefreshKnownProjects` ist kein Beleg für das Neuladen des verbundenen Projekts. Im Word-Aufgabenbereich von Citavi **Ansicht → Projekt neu laden** wählen und anschliessend **Aktualisieren** anklicken. [Lumivero beschreibt diesen Ablauf für Citavi 7.3](https://community.lumivero.com/s/article/Citavi-134DE-Nach-dem-Update-auf-Citavi-7-3-werden-Citavi-Nachweise-in-Word-nicht-mehr-aktualisiert). Word wurde weder gestartet noch automatisiert.

## Korrekturstand 0.19.1

Der PDF-Index speichert die Warteschlange einer Wiederholung in der zusätzlichen SQLite-Tabelle `retry_queue`. Ein bestehender Index wird beim nächsten freigegebenen Aufbau ergänzt. Jede fehlgeschlagene Datei wird nur einmal pro Wiederholungsdurchgang versucht. `more` zeigt noch offene Arbeit an, `retry_remaining` die davon ausstehenden Wiederholungen. Bleiben bei `more=false` Fehler, die betroffenen Dateien prüfen. Ein weiterer Aufruf startet dann einen neuen Durchgang. Die Offline-Suche liefert ausschliesslich fertig indexierte Dateien.

Die Regressionstests stehen in `tests/test_pdf_index.py`, `tests/test_v060_features.py` und im C#-Repository in `tests/C5PlanTests.cs`. Sie decken elf zeitweise nicht lesbare PDFs, verlorene Freigabe, entfernte und ausgetauschte Dateien, Word-Änderungsverfolgung und eine gesperrte Altdatei ab.

## Hintergrundauftrag ab 0.20.0

Die Sitzung hält eine exklusive Dateisperre für den automatischen Neuabgleich. Der Adapter schreibt den Fortschritt atomar in `rebaseline-job.json`. Ein zweiter Client kann den Status lesen, während Citavi die Sicherung erstellt. Der Host protokolliert den Abschluss als `rebaseline-result`. Nach einem Prozessabbruch wird der unterbrochene Auftrag beim nächsten Zugriff erkannt. Die Datei ersetzt nie den Archivnachweis. Für eine Wiederaufnahme gelten fünf Minuten ab Archiverstellung, identische Projektbindung und identischer Snapshot-Hash. Der Adapter prüft das Archiv erneut. Ein Neustart von Citavi erzeugt eine neue Sitzung.

Für den parallelen Python-Lauf `python -B tools/test_parallel.py -v` ausführen. Die Testmodule laufen in unabhängigen Kopien. Für die serielle Fehlersuche bleibt `python -B -m unittest discover -s tests` verfügbar.
