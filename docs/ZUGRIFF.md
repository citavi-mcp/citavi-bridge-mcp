# Welche Inhalte dürfen die Brücke verlassen?

Im Brückenfenster kontrollierst du zwei Freigaben. Der Schalter **PDF-Inhalte** gilt für die aktuelle Sitzung und ist beim Start aus. Mit **Freigeben** erlaubst du den Zugriff, mit **Ausschalten** beendest du ihn. Die zweite Freigabe betrifft Änderungen im Projekt. Ein Projekt im Modus `readonly` kann mit deiner Freigabe PDF-Inhalte liefern. Ein schreibfähiges Projekt kann bei ausgeschalteter PDF-Freigabe weiterhin bestimmte Metadaten bearbeiten.

![Die beiden getrennten Schalter in einer Beispielsitzung](brueckenfenster.png)

## Lokale Datei und Cloud-Projekt

Die Projektauswahl speichert in einer privaten XML-Datei ausschliesslich Projektname, Typ und lokalen Dateipfad oder Cloud-Kennung. Sie enthält keine Schreibfreigabe. Verwende die Auswahl nur selbst. Auch bei lokaler Speicherung des Projekts hängt die Verarbeitung der Antworten von der KI-App und ihrem Anbieter ab. Behandle Namen, Inhalte, Pfade, Snapshots und Journale vertraulich.

Die Brücke sperrt die von Windows über die OneDrive-Umgebungsvariablen gemeldeten Ordner. Andere synchronisierte Ordner, etwa von Dropbox, Google Drive oder iCloud Drive, erkennt sie nicht zuverlässig. Prüfe den Speicherort vor dem Verbinden selbst.

Die lokalen Modi sind `LocalReadOnly` und `LocalWrites`. `LocalWrites` ist **experimentell**: Der Praxistest mit einer echten `.ctv6` steht noch aus, verwende deshalb nur eine Kopie. Die Schreibverbindung prüft die Projektidentität, den Archivbeleg, den Plan und das Ergebnis. Für lokale Anhänge muss der normale Ordner Citavi Attachments neben der Projektdatei liegen. Externe, verschobene oder umgeleitete Anhänge können die Archivprüfung blockieren. Bei einer Abweichung abbrechen und die Ursache klären.

## Was bewirkt der PDF-Schalter?

| Vorgang | PDF-Freigabe aus |
| --- | --- |
| PDF-Text extrahieren oder durchsuchen | Gesperrt |
| Binärdatei eines Anhangs exportieren | Für alle Formate gesperrt, auch bei umbenannten PDFs |
| PDF-Markierung mit Dokumentzugriff vorbereiten oder anwenden | Gesperrt, auch in kombinierten Plänen |
| Neue Sicherung mit Anhängen erzeugen | Gesperrt, auch wenn der Neuabgleich sie automatisch erstellen würde |
| Titel, Namen von Anhängen und bibliografische Daten abrufen | Möglich |
| Vorhandene Wissenselemente, Zitate und Notizen durchsuchen | Möglich, auch wenn Texte ursprünglich aus einem PDF stammen |
| Lokale Word-Dokumente analysieren | Getrennte Funktion. Ein zugelassenes lokales DOCX kann auch ausserhalb von Inputs liegen. |

Ab Version 0.10.1 verwirft der Schreibtransport bei einer PDF-Sperre auch den frei formulierten Fehlertext der Brücke. Die Fehlerkennung und der Status des Schreibvorgangs bleiben sichtbar.

Die Sperre sitzt seit **0.10.0** auf der Citavi-Seite. Aktualisiere beide Seiten und die Startdatei. `bridge_status` zeigt `pdf_read_allowed`, mit `verbose=true` auch `pdf_read_gate_available`. Ist dieser Wert nicht wahr, steht er immer da. Nur wenn er wahr ist, meldet die Brücke den Zustand des Schalters. Der Adapter blockiert Dateizugriffe, neue Archive sowie Planvorbereitung und -anwendung bei fehlender oder unpassender Brückenversion. Bei `pdf-gate-version-mismatch` die passende Startdatei laden. Kein MCP-Auftrag kann den Schalter einschalten. Auch die Auswahl der Werkzeuggruppe `pdf` schaltet ihn nicht ein.

Die Freigabe gilt für **alle erreichbaren Anhänge der Sitzung**. Schalte sie nur für die benötigte Zeit ein und nach Abschluss wieder aus. Bei einem laufenden Auftrag warte auf dessen Ende. Wenn eine Sicherung nötig ist und du keine Anhänge freigeben möchtest, den Schreibvorgang aussetzen. Niemals Sicherheitsdateien löschen, um eine Sperre zu umgehen.

## Wer bestätigt eine Änderung?

Das entscheidet nur die Person vor dem Bildschirm, im Brückenfenster. Kein MCP-Auftrag kann die Schreibfreigabe, die Option oder die Antwort setzen.

| Einstellung | Wirkung |
| --- | --- |
| Häkchen **Jede Änderung einzeln bestätigen** aus (am Anfang) | Geprüfte Pläne laufen mit der Schreibfreigabe ohne weitere Rückfrage. Die KI plant und speichert eine Änderung in einem Schritt und nennt danach die alten Feldwerte. |
| Häkchen gesetzt | Vor jedem Plan zeigt das Fenster alle alten und neuen Werte und wartet höchstens zwei Minuten auf den Klick auf **Anwenden**. Die Schaltfläche wird erst aktiv, wenn die Liste bis zum Ende gelesen ist, und die Eingabetaste löst sie nie aus. Auch ein Neuabgleich mit Abweichungen fragt nach. |
| Immer | Das Fenster fragt, bevor ein Anhang gelöscht oder eine Speichersperre aufgehoben wird, und einmal je Sitzung vor dem Schreiben mit einer ungeprüften Citavi-Version. |

Das Fenster merkt sich das Häkchen für die nächste Sitzung. `bridge_status` meldet es als `control.confirmation` mit `each-plan` oder `off`. Ohne Bestätigung meldet die Brücke `user-declined` und hat nichts geändert. Der Adapter wiederholt den Auftrag nicht.

Ist das Häkchen gesetzt, zeigt `run_pdf_import_batch` alle Einträge in einer gemeinsamen Frage. Ein Eintrag gilt nur als bestätigt, wenn sein Plan genau dem gezeigten entspricht und dazwischen nichts anderes geschah. Sonst fragt das Fenster erneut. Ein Programm, das unter deinem Windows-Konto Fenster bedienen kann, hält die Anzeige nicht auf.

## Grenzen

- An den MCP-Client ausgegebene Inhalte können beim jeweiligen KI-Anbieter verarbeitet oder gespeichert werden. Prüfe vor der Freigabe, welche Nutzung du erlauben darfst.
- Der Schalter löscht keine bereits übertragenen Inhalte und sperrt keine alten Kopien, Suchindizes, Chatverläufe oder Archive. Interne Prüfungen können weiterhin Dateimetadaten und Prüfsummen verarbeiten.
- Ein Agent mit Shell-, Browser- oder Dateizugriff kann andere Zugangswege haben. Für vertrauliche Bestände auch dort Rechte begrenzen und lokale Arbeitsordner schützen. Falls selbst Zitate oder Metadaten geschützt sind, das Projekt nicht verbinden.
- `sdk_dirty=false` bestätigt keine Speicherung. Bei einem abgebrochenen Schreibauftrag zuerst den Zustand vergleichen. Nur einen vollständig bestätigten Plan mit passendem Hash und Speicheraufforderung speichern. Ein anderer Auftrag darf nicht blind wiederholt werden.
- Nach 48 Stunden kann die Brücke entbehrliche Snapshots und Checkpoints abgeschlossener Sitzungen entfernen. Schreibpläne, RIS-Exporte, exportierte Anhänge, Journale, offene Fälle und benötigte Verweise bleiben erhalten. Plane eine eigene [Sicherung](WIEDERAUFBAU.md).

[Zur Einrichtung](KI-EINRICHTUNG.md) · [Werkzeugkatalog](WERKZEUGE.md)

## PDF-Volltextsuche

1. Im Brückenfenster bei **PDF-Inhalte** auf **Freigeben** klicken. Mit der Werkzeuggruppe `pdf` oder `all-readonly` das Werkzeug `build_pdf_index` aufrufen. Wiederholen, solange `more` wahr ist. Pro Aufruf sind bis 250 Seiten möglich, je Datei bis 25. Der Aufbau setzt bei der letzten fertig verarbeiteten Seite fort. `more=false` beendet den Durchgang. Prüfe dann `counts.error` und `unavailable` auf fehlende Dateien. Ein erneuter Aufruf startet bei Bedarf einen weiteren Versuch für die fehlgeschlagenen PDFs. Nach zehn Fehlern pausiert die Brücke. `retry_remaining` zählt die noch ausstehenden Wiederholungen. Solange `more=true` ist, setzt der nächste Aufruf den Durchgang auch nach einem Neustart fort. Mehrspaltige Seiten liest der Index Spalte für Spalte. Einen Index aus einer älteren Version liest `build_pdf_index` beim nächsten Aufruf neu ein.
2. `search_all_pdfs(query="rechtliches Gehör", phrase=true)` sucht die Wortfolge. `prefix=true` ergänzt den letzten Wortanfang. `title` filtert nach einem Titelteil, `reference_type` nach dem exakten Citavi-Typ. `limit` und `offset` blättern durch die Treffer. Angezeigte Randnummern sind Schätzungen. Vor dem Zitieren die Seite prüfen.
3. Für die Suche ohne Makro zusätzlich **PDF-Index nach dem Schliessen 24 h offline freigeben** aktivieren und das Fenster normal schliessen. Erst jetzt funktioniert `offline=true` für dieses Projekt. Erneutes Verbinden widerruft die Freigabe. Zur vorzeitigen Sperre erneut verbinden und die zusätzliche Option ausgeschaltet lassen.

**Vertraulichkeit** · Im Ordner `Index` der Verbindung liegt der Volltext in `pdf-….sqlite3` im Klartext. Nur auf einem geschützten lokalen Rechner verwenden. Eine Sperre verhindert die Abfrage über die Brücke. Andere Programme mit Dateizugriff können die Daten weiterhin lesen. Zum Entfernen den MCP-Host beenden und die zugehörige PDF-Indexdatei löschen. Die Offline-Suche zeigt den letzten Indexstand.

Der Index umfasst lokal verfügbare, in Citavi verwaltete PDF-Anhänge. Externe Links werden ausgelassen. `unavailable` nennt fehlende Cache-Dateien und Fehler, `ocr_candidates` nennt leere Textschichten. Es findet keine OCR statt. Nach Änderungen den Aufbau wiederholen. Die Erkennung nutzt Anhangs-ID, Dateigrösse, Erstellungs- und Änderungszeit. Bei ersetzten Dateien mit identischen Merkmalen den Index neu erstellen.
