# Citavi mit deiner KI verbinden

> **Inoffizielle Erweiterung** · Citavi Bridge wird unabhängig von Lumivero entwickelt. Es besteht keine Partnerschaft mit dem Hersteller von Citavi. Eine offizielle Unterstützung oder Empfehlung durch Lumivero liegt nicht vor.

**Citavi Bridge 1.4.2 · Citavi 7.5 für Windows · Juristische Forschung**

«Habe ich beim Basler Kommentar zum ZGB überall Jahr und Auflage eingetragen?» Für eine solche Prüfliste reichen die Literaturangaben. Beginne mit einem unkritischen Beispielprojekt. Die Brücke lässt Änderungen und PDF-Inhalte zunächst gesperrt.

**Vor dem Verbinden** kläre, ob deine KI Titel, Notizen und bereits erfasste Zitate verarbeiten darf. Die PDF-Sperre lässt diese Angaben zugänglich. Auch bei einem lokalen Projekt kann der KI-Anbieter Inhalte empfangen. Dein Citavi-Passwort bleibt bei dir.

## Empfohlen für Citavi 7.5 unter Windows

0. Installiere einmalig das kostenlose Hilfsprogramm **uv**. Öffne dazu im Startmenü **Windows PowerShell** und führe `winget install --id astral-sh.uv -e` aus. uv richtet Python für die Brücke ein. Node.js brauchst du nicht zu installieren, Claude Desktop bringt es mit.
1. Lade das **Add-on-ZIP** und die Prüfsummen aus den [Downloads](https://github.com/citavi-mcp/citavi-bridge-mcp/releases). Prüfe das ZIP, entpacke es und lies `START.md`. Schliesse Citavi und starte `Installieren.ps1` über das Kontextmenü **Mit PowerShell ausführen**. Das Skript prüft zuerst, ob du in den Citavi-Ordner schreiben darfst und ob Citavi geschlossen ist. Fehlt etwas, nennt es den nächsten Schritt. Falls deine Hochschule Skripte oder Add-ons sperrt, wende dich an die IT.
2. Eine neue Verbindung beginnt immer mit **Nur lesen**.
   - **2a im Installationsfenster:** Klicke auf **Neues Projekt einrichten**. Wähle, ob dein Projekt in der Citavi Cloud oder als lokale Datei auf deinem Rechner liegt. Klicke auf **Jetzt installieren**.
   - **2b in Citavi:** Öffne dein Projekt und wähle **Extras → Citavi Bridge verbinden…**. Klicke auf **Neues Projekt einrichten**, danach auf **Projektauswahl speichern** und **Ordnerpfad kopieren**.
3. Öffne die `.mcpb` aus demselben Paket in Claude Desktop und gib diesen Verbindungsordner an. Schreibe Claude in einem neuen Chat: «Prüfe die Verbindung zu Citavi. Richte sie mit meiner gespeicherten Projektauswahl ein, falls sie neu ist.» Beim ersten Mal lädt uv Python und weitere Bausteine aus dem Internet. Das kann einige Minuten dauern, ohne dass du einen Fortschritt siehst. Lass Claude Desktop so lange offen. Wähle erneut den Menüpunkt in Citavi und klicke jetzt auf **Bestehende Verbindung öffnen**. Wähle dein Projekt in der Liste. Fehlt es dort, klicke auf **Andere Verbindung wählen…** und öffne die `machine.json` in deinem Verbindungsordner.
4. Bitte Claude um `bridge_status`. Kontrolliere im Brückenfenster die vier Prüfpunkte. Alle Werkzeuge sind in diesem Chat sofort benutzbar; die Erweiterung musst du nicht aus- und einschalten. Später reicht pro Sitzung der Menüpunkt in Citavi.

[Schritt für Schritt](https://github.com/citavi-mcp/citavi-bridge-mcp/blob/main/docs/KI-EINRICHTUNG.md) · [Makro als Ausweichweg](https://github.com/citavi-mcp/citavi-bridge-mcp/blob/main/distribution/Makro.md) · [Agenteninstallation als Ausweichweg](https://github.com/citavi-mcp/citavi-bridge-mcp/blob/main/AGENTS.md)

### Wenn ein Häkchen fehlt

| Prüfpunkt | Was du tun kannst |
| --- | --- |
| Citavi-Projekt gefunden | Öffne das gewählte Projekt. Stimmen Name oder Speicherort nicht, wähle die passende Verbindung. |
| Python-Umgebung bereit | Beim ersten Start warte einige Minuten. Meldet Claude in dieser Zeit einen Fehler, schalte die Erweiterung danach aus und wieder ein. Prüfe sonst `setup_status`, die Installation von uv und einen kurzen lokalen Verbindungsordner. Meldet Citavi nach einem Update eine geänderte Python-Umgebung, vergleiche die Angaben und wähle **Neue Umgebung bestätigen**. Weisst du von keinem Update, wähle **Abbrechen** und frage deine IT. |
| Claude oder KI-Client verbunden | Öffne einen Chat mit aktivierter Erweiterung und rufe `bridge_status` auf. |
| Erster Lesetest bestanden | Lass das Fenster offen und wiederhole den Lesetest. Bei einem Fehler kopiere die Diagnose. |

Für den Start brauchst du Citavi 7.5 auf Windows, Claude Desktop und [uv](https://docs.astral.sh/uv/). Der Verbindungsordner enthält auch die einseitige `KURZANLEITUNG.md`.

**Suche und Prüflisten einschalten.** Trage in den Einstellungen der Erweiterung im Feld **Werkzeuggruppen (optional)** `search,analysis` ein. Schalte die Erweiterung danach aus und wieder ein. Ein leeres Feld lässt nur die Grundwerkzeuge zu, damit die KI ab Werk möglichst wenig Zugriff hat. Bei einem unbekannten Namen starten ebenfalls nur die Grundwerkzeuge, `setup_status` nennt dann die gültigen Namen.

**Schreibfreigabe** startet immer auf **Nein**. **Bis zum Speichern** gilt für einen geprüften Vorgang bis zum Speichern oder Neuabgleich. **Ganze Sitzung** erlaubt mehrere Vorgänge bis zum Schliessen. Bei einem Fehler kann die Brücke die Freigabe früher zurücksetzen und nennt den Grund. Bei **PDF-Inhalte** kannst du jederzeit zwischen Aufträgen **Freigeben** oder **Ausschalten** wählen. Die zusätzliche Offline-Freigabe bleibt freiwillig und endet nach spätestens 24 Stunden.

Mit der Schreibfreigabe führt die KI geprüfte Pläne ohne weitere Rückfrage aus. Änderungen erledigt sie in einem Schritt und nennt danach die alten Feldwerte. Setze das Häkchen **Jede Änderung einzeln bestätigen**, wenn du jeden Plan zuerst sehen willst. Dann zeigt das Brückenfenster alle alten und neuen Werte und wartet auf deinen Klick auf **Anwenden**. Ohne Antwort innert zwei Minuten, mit **Abbrechen** oder mit **Esc** ändert sich nichts, und die Schreibfreigabe steht wieder auf **Nein**. Bis zu zehn Importe können gemeinsam erscheinen und brauchen dann nur eine Antwort. Das Häkchen ist am Anfang aus, und das Fenster merkt sich deine Wahl. Vor dem Löschen eines Anhangs, dem Aufheben einer Speichersperre und dem Schreiben mit einer ungeprüften Citavi-Version fragt es immer.

## Welchen Ordner brauche ich?

| Vorhaben | Ordner im ZIP | Wirkung |
| --- | --- | --- |
| Lokale Literatur prüfen | `LocalReadOnly` | Nur Lesen in der geöffneten lokalen Datei. |
| Lokal bearbeiten | `LocalWrites` | **Experimentell.** Bearbeitet die ausgewählte lokale Datei. Verwende dafür nur eine Kopie, weil der Praxistest mit einer echten `.ctv6` noch aussteht. |
| Cloud-Literatur prüfen | `readonly` | Nur Lesen im geöffneten Cloud-Projekt. |
| In der Cloud üben | `CloudTestWrites` | Ein separates Projekt muss schon bestehen, etwa `CitaviBridgeTest-Mietrecht`. Der Anfang `CitaviBridgeTest-` ist Pflicht. Änderungen werden wirklich synchronisiert. |
| Cloud-Original bearbeiten | `CloudOriginalWrites` | Änderungen betreffen dein echtes Cloud-Projekt. Erst nach dem Test einsetzen. |

Der Assistent richtet immer eine Leseverbindung ein. Die lokale Projektdatei muss auf einer festen lokalen Festplatte liegen, ausserhalb der Verbindungsordner, von Netzlaufwerken und von synchronisierten Verzeichnissen. Bewahre Sicherungen separat auf. `LocalTest` bleibt technischen Tests vorbehalten.

**Speicherort prüfen.** Die Brücke sperrt die von Windows über die OneDrive-Umgebungsvariablen gemeldeten Ordner. Andere synchronisierte Ordner, etwa von Dropbox, Google Drive oder iCloud Drive, erkennt sie nicht zuverlässig. Prüfe den Speicherort vor dem Verbinden selbst.

### Später Änderungen erlauben

Richte für den Schreibbetrieb einen **separaten neuen Verbindungsordner** ein. Schliesse vorher die Lesesitzung. Eine zweite gleichzeitig aktive Installation ist unnötig. Verwende ausschliesslich die gewünschte Datei oder das gewünschte Cloud-Projekt.

- **Lokal (experimentell)** verwende eine Kopie deines Projekts. Gib der KI den exakten Namen und den kompletten Pfad zur `.ctv6`-Datei. Bitte sie um `setup_initialize` mit `project_name`, `project_path`, `write_mode="LocalWrites"` und `confirm_local_writes=true`. Das gilt nur bei deiner ausdrücklichen Zustimmung. Eine Einrichtung ohne Bestätigung bleibt gesperrt.
- **Cloud** gib dem Assistenten für die manuelle Einrichtung den Namen und die Projektadresse aus Citavi Web. Verwende `project_name`, `cloud_id` und den gewünschten Cloud-Modus. `CloudOriginalWrites` verlangt zusätzlich `confirm_original_writes=true` und deine ausdrückliche Zustimmung.
- **In beiden Fällen** muss die KI-App die Werkzeuggruppe `all-readonly,write` aktivieren. Add-on oder Makro müssen zum Modus der neuen Verbindung passen. Beim Add-on beendest du dafür Citavi, startest `Installieren.ps1`, wählst **Bestehende Verbindung aktualisieren** und die neue `machine.json`. Beim Makro öffnest du die Datei aus dem Ordner mit dem Namen des Modus. Passt etwas nicht, nennt Citavi beide Seiten. Die Schreibfreigabe gibst du im Brückenfenster selbst. Die KI kündigt eine Änderung kurz an und speichert sie gleich. Willst du jede zuerst bestätigen, setze dort das Häkchen **Jede Änderung einzeln bestätigen**. Nach einer Fehlermeldung zuerst vergleichen, niemals blind wiederholen.
- Wähle bei **PDF-Inhalte** zuerst **Freigeben** und zum Widerruf **Ausschalten**. Der Schalter gilt für diese Sitzung. Die Freigabe erlaubt auch den Export von Anhängen und das Erstellen neuer Archive mit Dateien. Für eine automatische Sicherung ist die Freigabe erforderlich. Du kannst stattdessen einen passenden geprüften Archivbeleg verwenden.

## Typische Speicherorte

Öffne mit **Windows + E** den Explorer. Füge Ordnerpfade oben in die Adresszeile ein. Windows löst `%LOCALAPPDATA%` für dein Benutzerkonto auf.

| Gesucht | Beispiel |
| --- | --- |
| Programm | `C:\Program Files (x86)\Citavi 7\bin\Citavi.exe` |
| Nur für das Add-on | `C:\Program Files (x86)\Citavi 7\AddOns` neben `bin` |
| Lokale Projekte | **Dokumente → Citavi 7 → Projects** |
| Lokale Sicherungen | **Dokumente → Citavi 7 → Backup** |
| Verbindungen des Assistenten | `%LOCALAPPDATA%\CitaviBridge\Connections` mit einem eigenen Unterordner pro Einrichtung |

**AddOns fehlt?** Beim Makro brauchst du diesen Ordner nicht. Für das Add-on prüfe zuerst den Installationsort im Assistenten oder über **Eigenschaften → Ziel** der Citavi-Verknüpfung. Gehe von `bin` eine Ebene hoch. Dort kann die IT `AddOns` bei Bedarf anlegen. [Citavi-Verzeichnisse](https://www1.citavi.com/sub/manual7/de/citavi_folder_structure.html) · [Add-ons installieren](https://www1.citavi.com/sub/manual7/de/installing_add-ons_via_registry.html)

## Ist der Literaturindex aktuell?

Frage die KI nach `index_status`. Die Brücke zeigt das vorhandene Schema (`index_schema_version`), das erwartete Schema (`index_expected_schema_version`) und die Übereinstimmung (`index_schema_current`). `bridge_status` und `sync_index` nennen sie, wenn das Schema nicht passt, `bridge_status` mit `verbose=true` immer.

Bei Schema 4 und erwartetem Schema 5 bitte die KI um `sync_index`. Dafür muss die Brücke verbunden sein. Danach sollten beide Werte 5 und `index_schema_current` wahr sein. Ein passendes Schema kann trotzdem alte Titeldaten enthalten. `index_stale` berücksichtigt auch das Alter. Bei einem neueren Schema prüfe zuerst die installierte Erweiterung.

## Neuabgleich mit automatischer Sicherung

Prüfe zuerst mit `compare_write_state`, ob die Änderungen beabsichtigt sind. Lass die Brücke offen. Gib bei Bedarf PDF-Inhalte für die vollständige Sicherung frei und wähle die passende Schreibfreigabe. Bitte die KI, `rebaseline_write_state` ohne Pfad aufzurufen. Mit dem Häkchen **Jede Änderung einzeln bestätigen** zeigt das Brückenfenster Abweichungen vom letzten geprüften Stand und wartet auf deine Bestätigung.

Bei `running` ist der Auftrag gestartet und nennt unter `data.archives_to_prune_on_success` vorab die älteren automatischen Sicherungen, die bei Erfolg **endgültig gelöscht** werden (nicht in den Papierkorb). Standardmässig behält die Brücke neben der neuen Sicherung das letzte vorherige automatische Archiv (`keep_previous_archives=1`, konfigurierbar von `0` bis `10`). Manuell benannte, neuere und projektfremde Sicherungen werden nie angefasst. Frage mit `bridge_status` nach Phase und Dauer unter `data.rebaseline_job`. Ein erneuter Start mit denselben Optionen während des Laufs liefert dieselbe Auftragsnummer. Das Ergebnis unter `result` und das Audit-Ereignis `rebaseline-result` nennen die tatsächlich gelöschten Dateinamen unter `pruned_old_archives`. Erst nach `completed` und mit `write_ready=true` weiterschreiben. Bei `failed` oder `interrupted` zuerst den Projektstand prüfen. Nach einem Adapterneustart kann die Brücke in derselben Citavi-Sitzung ein höchstens fünf Minuten altes Archiv nach vollständiger Prüfung gegen einen frischen, identischen Snapshot wiederverwenden.

## Update und Hilfe

1. Prüfe offene Speicheraufträge. Beende die Brücke und Citavi. Sichere den Verbindungsordner.
2. Verwende das geprüfte Add-on-ZIP und die Erweiterung **derselben Version**. Starte `Installieren.ps1` erneut und wähle die bestehende `machine.json`. Das Skript wählt den Modus, prüft die DLL und bewahrt die bisherige Datei als `.bak` auf. Öffne die neue `.mcpb`, wähle denselben Verbindungsordner und bitte Claude um `setup_status` und bei Bedarf `setup_update`.
3. Starte Citavi neu. Hat das Update die Python-Umgebung verändert, kündigt `setup_update` an, dass Citavi beim nächsten Verbinden einmal danach fragt. Das kommt vor, wenn uv oder Python seit dem letzten Start aktualisiert wurde. Das Menü verwendet die geladene Add-on-DLL mit ihrer fest geprüften Brückenfassung. Ein zuvor im Makroeditor geöffnetes Makro bleibt dort unverändert. Starte es nicht zusätzlich.
4. Nach `setup_update` sind alle Werkzeuge im selben Chat benutzbar, auch in weiteren offenen Chatfenstern beim nächsten Aufruf. Solange noch ein Schreib- oder Speicherauftrag, ein Neuabgleich oder eine Sicherung läuft, lehnt `setup_update` ab und nennt den Grund. Meldet es eine gesperrte Datei, schliesse das andere Programm und wiederhole den Schritt; die bisherige Umgebung bleibt benutzbar.
5. Prüfe `bridge_status` und **Verbunden**. Bei abweichenden Versionen zuerst beide Komponenten abgleichen. Bei einer Sperre kein zweites Apply auslösen. `Diagnose kopieren` liefert nur den technischen Zustand. Prüfe vor dem Weitergeben trotzdem den kopierten Text.

[Werkzeuge](https://github.com/citavi-mcp/citavi-bridge-mcp/blob/v1.4.2/docs/WERKZEUGE.md) · [Freigaben](https://github.com/citavi-mcp/citavi-bridge-mcp/blob/v1.4.2/docs/ZUGRIFF.md)

## Optional im Add-on · In Citavi weiterarbeiten

Standardmässig bleibt Citavi während der Verbindung gesperrt. Zum Testen halte im Menü **Extras** beim Klick auf **Citavi Bridge verbinden…** die **Umschalttaste (Shift)** gedrückt. Prüfe, ob im Bestätigungsfenster «Testmodus · In Citavi weiterarbeiten» steht. Die Wahl gilt nur für diesen Start. Öffne zum Ausprobieren ein entbehrliches Testprojekt. Das Makro startet immer im bisherigen Modus.

Im Testmodus kannst du zwischen Aufträgen in Citavi arbeiten. Bei einer Änderung von Hand nach der Planerstellung den alten Plan verwerfen und neu planen. Während des Schreibens und Speicherns sind die Citavi-Fenster gesperrt. Warte die Speicherbestätigung ab, bevor du wieder Änderungen eingibst. Bei einem Konflikt den Stand vergleichen und die Ursache klären. Wechsle das Projekt erst nach dem Beenden der Verbindung. Die Freigaben für Schreiben und PDF-Inhalte bleiben getrennt und sind beim Start aus.
