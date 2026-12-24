# Citavi Bridge

> **Unabhängiges Drittprojekt**
>
> Citavi Bridge ist eine inoffizielle Erweiterung für Citavi. Es besteht keine organisatorische oder geschäftliche Partnerschaft mit Lumivero, dem Hersteller von Citavi. Das Projekt wird von Lumivero weder offiziell unterstützt noch empfohlen. Der Name «Citavi» bezeichnet die Software, mit der die Brücke kompatibel ist.

**Mit einem KI-Assistenten in Citavi 7 recherchieren, Quellen prüfen und Änderungen vorbereiten.** Citavi Bridge verbindet ein geöffnetes Citavi-Projekt unter Windows mit einem MCP-Client wie Claude Desktop. Du entscheidest im Citavi-Fenster, ob der Assistent PDF-Inhalte lesen oder Änderungen ausführen darf.

[Installation](docs/KI-EINRICHTUNG.md) · [Werkzeuge](docs/WERKZEUGE.md) · [Datenschutz](docs/ZUGRIFF.md) · [Wiederherstellung](docs/WIEDERAUFBAU.md) · [Downloads](https://github.com/citavi-mcp/citavi-bridge-mcp/releases)

## Empfohlen für Citavi 7.5 unter Windows

0. Installiere einmalig das kostenlose Hilfsprogramm **uv**. Öffne dazu im Startmenü **Windows PowerShell** und führe `winget install --id astral-sh.uv -e` aus. uv richtet Python für die Brücke ein. Node.js brauchst du nicht zu installieren, Claude Desktop bringt es mit.
1. Lade das **Add-on-ZIP** und die Prüfsummen aus den [Downloads](https://github.com/citavi-mcp/citavi-bridge-mcp/releases). Prüfe das ZIP, entpacke es und lies `START.md`. Schliesse Citavi und starte `Installieren.ps1` über das Kontextmenü **Mit PowerShell ausführen**. Das Skript prüft zuerst, ob du in den Citavi-Ordner schreiben darfst und ob Citavi geschlossen ist. Fehlt etwas, nennt es den nächsten Schritt. Falls deine Hochschule Skripte oder Add-ons sperrt, wende dich an die IT.
2. Eine neue Verbindung beginnt immer mit **Nur lesen**.
   - **2a im Installationsfenster:** Klicke auf **Neues Projekt einrichten**. Wähle, ob dein Projekt in der Citavi Cloud oder als lokale Datei auf deinem Rechner liegt. Klicke auf **Jetzt installieren**.
   - **2b in Citavi:** Öffne dein Projekt und wähle **Extras → Citavi Bridge verbinden…**. Klicke auf **Neues Projekt einrichten**, danach auf **Projektauswahl speichern** und **Ordnerpfad kopieren**.
3. Öffne die `.mcpb` aus demselben Paket in Claude Desktop und gib diesen Verbindungsordner an. Schreibe Claude in einem neuen Chat: «Prüfe die Verbindung zu Citavi. Richte sie mit meiner gespeicherten Projektauswahl ein, falls sie neu ist.» Beim ersten Mal lädt uv Python und weitere Bausteine aus dem Internet. Das kann einige Minuten dauern, ohne dass du einen Fortschritt siehst. Lass Claude Desktop so lange offen. Wähle erneut den Menüpunkt in Citavi und klicke jetzt auf **Bestehende Verbindung öffnen**. Wähle dein Projekt in der Liste. Fehlt es dort, klicke auf **Andere Verbindung wählen…** und öffne die `machine.json` in deinem Verbindungsordner.
4. Bitte Claude um `bridge_status`. Kontrolliere im Brückenfenster die vier Prüfpunkte. Lade die Erweiterung einmal neu, damit der Einrichtungsmodus durch die vollständige Werkzeugliste ersetzt wird. Später reicht pro Sitzung der Menüpunkt in Citavi.

[Schritt für Schritt](https://github.com/citavi-mcp/citavi-bridge-mcp/blob/main/docs/KI-EINRICHTUNG.md) · [Makro als Ausweichweg](https://github.com/citavi-mcp/citavi-bridge-mcp/blob/main/distribution/Makro.md) · [Agenteninstallation als Ausweichweg](https://github.com/citavi-mcp/citavi-bridge-mcp/blob/main/AGENTS.md)

## Fragen aus der juristischen Forschung

- **Kommentare** · «Welche Auflagen des Basler Kommentars zum ZGB habe ich erfasst? Zeige mir die genauen Titel und markiere fehlende Angaben.»
- **Zeitschriften** · «Bei welchen Aufsätzen fehlt die Seitenangabe? Erstelle eine Prüfliste ohne Ergänzungen.»
- **Literaturverzeichnis** · «Welche Titel tragen dieselbe DOI? Zeige die Datensätze paarweise. Führe nichts zusammen.»
- **Dissertation** · «Vergleiche die Gliederung meiner freigegebenen Word-Datei mit meinen Citavi-Kategorien. Liste Abweichungen auf.»

Für diese Fragen trägst du in den Einstellungen der Erweiterung im Feld **Werkzeuggruppen (optional)** `search,analysis` ein. Schalte die Erweiterung danach aus und wieder ein. Ein leeres Feld lässt nur die Grundwerkzeuge zu.

Beginne mit der Leseverbindung. Sage der KI, welche Informationen sie anzeigen darf. Bei fehlenden Daten soll sie nachfragen.

### Erste Fragen an die Brücke

- „Suche Titel zum rechtlichen Gehör. Zeige Autor, Jahr und Titel.“
- „Welche Titel haben möglicherweise dieselbe DOI? Erstelle eine Prüfliste und ändere nichts.“
- „Lies die Überschriften meines Word-Dokuments und vergleiche sie mit dem Kategorienbaum.“

Auch dafür reicht `search,analysis`. [Alle Werkzeuggruppen](docs/WERKZEUGE.md). Ein lokaler Index kann auch Informationen aus einer früheren Sitzung enthalten.

## Was die Brücke kann

| Bereich | Beispiele | Gruppe |
| --- | --- | --- |
| Verbindung und Projekt | `bridge_status`, `list_references`, `get_field`, `export_snapshot` | `core` |
| Literatur und Austausch | `search_references`, `get_reference_detail`, `export_bibtex`, `export_ris` | `search` |
| Zitate, Kategorien, Aufgaben | `search_knowledge_items`, `list_categories_tree`, `list_tasks` | `knowledge` |
| Dubletten und Word | `find_duplicates`, `list_word_placeholders`, `plan_chapter_category_diff` | `analysis` |
| Ähnliche Titel und Gedanken | `semantic_search` | `semantic` |
| Anhänge und Volltext | `list_attachments`, `pdf_extract_text`, `pdf_search_text` | `pdf` |
| Geprüfte Änderungen | `make_change`, `prepare_change`, `apply_write_plan`, `run_pdf_import_batch` | `write` |

**[Alle Werkzeuge nachschlagen](docs/WERKZEUGE.md)** · Mit Pflichtargumenten, Optionen und typischen Abläufen. Die verfügbaren Werkzeuge hängen vom Einrichtungszustand und den gewählten Gruppen ab.

## Deine Freigaben

**Schreibfreigabe** startet immer auf **Nein**. **Bis zum Speichern** gilt für einen geprüften Vorgang bis zum Speichern oder Neuabgleich. **Ganze Sitzung** erlaubt mehrere Vorgänge bis zum Schliessen. Bei einem Fehler kann die Brücke die Freigabe früher zurücksetzen und nennt den Grund. Bei **PDF-Inhalte** kannst du jederzeit zwischen Aufträgen **Freigeben** oder **Ausschalten** wählen. Die zusätzliche Offline-Freigabe bleibt freiwillig und endet nach spätestens 24 Stunden.

Mit der Schreibfreigabe führt die KI geprüfte Pläne ohne weitere Rückfrage aus. Änderungen erledigt sie in einem Schritt und nennt danach die alten Feldwerte. Setze das Häkchen **Jede Änderung einzeln bestätigen**, wenn du jeden Plan zuerst sehen willst. Dann zeigt das Brückenfenster alle alten und neuen Werte und wartet auf deinen Klick auf **Anwenden**. Ohne Antwort innert zwei Minuten, mit **Abbrechen** oder mit **Esc** ändert sich nichts, und die Schreibfreigabe steht wieder auf **Nein**. Bis zu zehn Importe können gemeinsam erscheinen und brauchen dann nur eine Antwort. Das Häkchen ist am Anfang aus, und das Fenster merkt sich deine Wahl. Vor dem Löschen eines Anhangs, dem Aufheben einer Speichersperre und dem Schreiben mit einer ungeprüften Citavi-Version fragt es immer.

**PDF-Inhalte** sind zu Sitzungsbeginn gesperrt. Auch der binäre Export eines Anhangs, Markierungen mit PDF-Zugriff und neue Sicherungen mit Dateien brauchen die Freigabe. Bereits als Zitat oder Notiz erfasster Text kann weiterhin in Suchergebnissen erscheinen. Ausgaben können an den Anbieter deines KI-Clients gelangen.

**Schreiben** braucht einen passenden Modus, die Werkzeuggruppe `write` und eine lokale Bestätigung. Der lokale Schreibmodus `LocalWrites` ist **experimentell**. Verwende dafür nur eine Kopie deines Projekts, weil der Praxistest mit einer echten `.ctv6` noch aussteht. Prüfe danach das Ergebnis in Citavi. Bei unklarem Ausgang zuerst den Zustand vergleichen. [Freigaben, Sicherungen und Grenzen](docs/ZUGRIFF.md)

## Hilfe und Fehlermeldungen

Melde Probleme mit der Brücke direkt beim Projekt. Wähle [Einrichtung und KI-Verbindung](https://github.com/citavi-mcp/citavi-bridge-mcp/issues) oder [Add-on, Makro und Brückenfenster](https://github.com/citavi-mcp/citavi-file-bridge/issues). Ohne Zugriff auf GitHub kannst du dich an die Person wenden, die dir das Paket gegeben hat.

Nenne die Versionen von Citavi und der Brücke, die Startvariante, den Modus und den Schritt, an dem der Fehler auftritt. Verwende erfundene Beispieldaten. Lass private Pfade, Projektdateien, Protokolle und Chatverläufe weg. Veröffentliche keine Details zu Sicherheitslücken in einem Issue. Dafür gibt es einen [vertraulichen Meldeweg](https://github.com/citavi-mcp/citavi-bridge-mcp/blob/main/SECURITY.md).

## Entwicklung und Betrieb

Version **1.3.0** bindet [citavi-file-bridge](https://github.com/citavi-mcp/citavi-file-bridge/tree/bruecke-10.1-v1.3.0) mit dem Planformat `10.1-rc15` ein. Die genaue Herkunft steht im [Brückenmanifest](docs/BRIDGE-HERKUNFT.json).

[Agentenanleitung](AGENTS.md) · [Portable Einrichtung](PORTABLE.md) · [Pakete bauen](distribution/README.md) · [Neu aufsetzen und sichern](docs/WIEDERAUFBAU.md) · [Neuerungen und frühere Versionen](docs/HISTORIE.md)

## Lizenz und Dank

[MIT-Lizenz](LICENSE) · [Urheber- und Drittanbieterhinweise](NOTICE.md)

Danke an **Dennis Hertell** für [ClaudeCitavi](https://github.com/DennisHertell/ClaudeCitavi), veröffentlicht unter MIT. Die Brücke nutzt angepasste Teile der SDK-, PDF-, Anhangs- und Wissensfunktionen aus Version 0.4.1. Die Zitierbarkeitsprüfung wurde davon inspiriert. Copyright (c) 2026 Dennis Hertell. Citavi Bridge ist ein unabhängiges Projekt. Citavi und die SDK-Bibliotheken werden separat installiert.

[Übergabe für die Weiterentwicklung](docs/UEBERGABE.md) mit Build, Tests, Update, Rückkehr und Schreibsperren.

## Optional im Add-on · In Citavi weiterarbeiten

Standardmässig bleibt Citavi während der Verbindung gesperrt. Zum Testen halte im Menü **Extras** beim Klick auf **Citavi Bridge verbinden…** die **Umschalttaste (Shift)** gedrückt. Prüfe, ob im Bestätigungsfenster «Testmodus · In Citavi weiterarbeiten» steht. Die Wahl gilt nur für diesen Start. Öffne zum Ausprobieren ein entbehrliches Testprojekt. Das Makro startet immer im bisherigen Modus.

Im Testmodus kannst du zwischen Aufträgen in Citavi arbeiten. Bei einer Änderung von Hand nach der Planerstellung den alten Plan verwerfen und neu planen. Während des Schreibens und Speicherns sind die Citavi-Fenster gesperrt. Warte die Speicherbestätigung ab, bevor du wieder Änderungen eingibst. Bei einem Konflikt den Stand vergleichen und die Ursache klären. Wechsle das Projekt erst nach dem Beenden der Verbindung. Die Freigaben für Schreiben und PDF-Inhalte bleiben getrennt und sind beim Start aus.

## Zeitschriften, Dokumententypen und Personen

Zeitschriften lassen sich ohne Titel anlegen oder in Gruppen bis 25 Einträgen bearbeiten. Für die jahrgangsweise Paginierung wähle `Annually`. Die Brücke vergleicht die erwarteten Namen, und die Antwort nennt die betroffenen Titel. Auch bei einer blossen Grossschreibung bleibt die ID erhalten. Beide Richtungen zwischen `JournalArticle` und `UnpublishedWork` sind möglich. Beim Ausblenden der Zeitschrift bleibt ihre Zuordnung erhalten. Ein explizit angegebenes Geschlecht hat Vorrang vor der automatischen Zuordnung. Verwende nur bestätigte Angaben.
