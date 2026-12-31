# Neuerungen und frühere Versionen

Zur Installation der aktuellen Version siehe die [Startseite](../README.md).

## Neu in 1.4.2

Diese Version ist mit automatischen Tests und den Citavi-Programmbibliotheken geprüft, aber noch nicht in einem laufenden Citavi. Probiere Änderungen zuerst mit einem Testprojekt aus.

### Weniger Tokens

- `bridge_status`, `index_status`, `sync_index`, `setup_status` und `setup_update` nennen nur noch, was der nächste Schritt braucht und was vom Üblichen abweicht. Ein ruhiger Verbindungsstatus ist dadurch rund ein Viertel so lang. `bridge_status` und `setup_status` nennen mit `verbose=true` weiterhin alles, und bei einem Fehler oder einem nötigen Vergleich steht ohnehin alles da.
- `list_attachments` nimmt mit `reference_ids` bis zu 50 Titel in einem Aufruf. Titel, die es im Projekt nicht gibt, stehen einzeln in der Antwort und halten die übrigen nicht auf.
- `get_reference_detail` lässt technische Citavi-Felder weg, etwa Textformate, das Sortierdatum und Benutzernamen. Etiketten stehen nur da, wenn sie gesetzt sind.
- Die Erklärungen von `describe_write_schemas` sind zusammen rund ein Sechstel kürzer.

### Schnelleres Schreiben

- Die Brücke prüft vor jeder einzelnen Änderung weiterhin die Prüfsumme des gespeicherten Planstands. Solange sie gleich bleibt, liest sie die mehrere Megabyte grosse Datei nicht jedes Mal neu ein. Diese Prüfung dauert im Test noch 3 statt 48 Millisekunden.
- Die Prüfsumme einer grossen Sicherung braucht rund ein Drittel der Zeit.
- Nach jedem Plan räumt der Adapter alte Plandateien auf, ohne alle vollständig einzulesen.

### Einrichtung

- Auch `setup_rebind` lehnt einen Verbindungsordner ab, den eine neuere Erweiterung eingerichtet hat.

## Neu in 1.4.1

Mit automatischen Tests geprüft und in Citavi 7.5.0.3 an einem echten Cloud-Projekt lesend erprobt: Verbindung nach dem Update ohne Neustart der Erweiterung aktualisieren, verbinden, Suchindex aufbauen, Stand vergleichen. Schreiben und Zurücknehmen sind mit 1.4.1 nicht in einem laufenden Citavi erprobt.

- Nach `setup_initialize` und `setup_update` sind alle Werkzeuge im selben Chat benutzbar. Die Erweiterung musst du nicht mehr aus- und einschalten.
- Die Werkzeugliste ist in jedem Zustand dieselbe. Bis die Verbindung eingerichtet ist, antworten die Betriebswerkzeuge `setup-required` und nennen den nächsten Schritt.
- Schreibwerkzeuge stehen in der Liste, sobald die Werkzeuggruppe `write` eingetragen ist. Ob sie schreiben dürfen, entscheidet bei jedem Aufruf der Modus der Verbindung.
- `setup_update` lehnt ab, solange ein Schreibauftrag, ein Speichervorgang oder eine Sicherung läuft oder ungeklärt ist. Nur beim Update eines älteren Ordners hält ein bloss ungeklärter Auftrag nicht auf; er wird genannt, weil ihn erst die neue Brücke klären kann.
- Eine ältere, noch laufende Erweiterung stuft einen neueren Verbindungsordner nicht zurück.

## Neu in 1.4.0

Diese Version ist mit automatischen Tests und den Citavi-Programmbibliotheken geprüft, aber noch nicht in einem laufenden Citavi. Probiere Änderungen zuerst mit einem Testprojekt aus.

- Der Kapitelabgleich läuft in einem Zug: `plan_chapter_category_diff` legt den Plan lokal ab, `make_change` mit `apply_chapter_plan` wendet ihn an, `undo_chapter_plan` nimmt ihn zurück. Er entfernt nur, was er selbst zugeordnet hat, und löscht nichts von Hand Angelegtes.
- Ebenen zählen nur, wenn das Dokument sie benutzt. Auf Wunsch tragen die Kategorien die Gliederungsnummern aus dem Inhaltsverzeichnis, und nicht zitierte Titel kommen in eine Sammelkategorie.
- Eine lange Sicherung bricht den Neuabgleich nicht mehr ab. Die Brücke wartet bis zu 20 Minuten und übernimmt eine verspätete Sicherung.
- Hat Citavi nur Dateien in den Zwischenspeicher geladen, gilt das beim Vergleich nicht mehr als Abweichung.
- Die Bindung einer Word-Datei an ein Cloud-Projekt wird erkannt.
- Ist die Antwortdatei beim Lesen gesperrt, liest der Adapter sie erneut, ohne den Auftrag zu wiederholen.
- Ein Plan darf mehr Kategorien anlegen.

## Neu in 1.3.1

Diese Version ist mit automatischen Tests und den Citavi-Programmbibliotheken geprüft, aber noch nicht in einem laufenden Citavi. Probiere Änderungen zuerst mit einem Testprojekt aus.

- Hat sich die Python-Umgebung seit dem letzten Start geändert, zeigt Citavi, was neu ist, und du bestätigst sie mit einem Klick. Bisher musstest du dafür eine Prüfdatei löschen. Ohne deine Bestätigung startet weiterhin nichts.
- `setup_update` und `setup_rebind` sagen vorher, dass Citavi danach fragen wird. Das kommt vor, wenn uv oder Python seit dem letzten Start aktualisiert wurde.
- Eine beschädigte Prüfdatei wird weiterhin abgewiesen und nie per Klick ersetzt.
- Die Dialoge des Add-ons schneiden lange Texte nicht mehr ab, auch nicht bei vergrösserter Anzeige in Windows.

Die Brücke selbst ist unverändert. Lies [Update und Hilfe](KI-EINRICHTUNG.md#update-und-hilfe), bevor du aktualisierst.

## Neu in 1.3.0

Diese Version ist mit automatischen Tests und den Citavi-Programmbibliotheken geprüft, aber noch nicht in einem laufenden Citavi. Probiere Änderungen zuerst mit einem Testprojekt aus.

### Änderungen in einem Schritt

- Die KI plant, wendet an und speichert eine Änderung mit einem einzigen Aufruf (`make_change`) statt mit dreien und fragt dafür nicht nach. Das gilt auch für Zusammenführungen, Typwechsel und Importe. Die Brücke prüft dabei dasselbe wie bisher, und die Schreibfreigabe gilt unverändert.
- Die Antwort nennt bei Feldern die alten Werte, bei Zusammenführungen die betroffenen Titel, bei Importen die nicht übernommenen Angaben und, wo die Brücke eine Rücknahme kennt, gleich den Aufruf dafür. Er steht neu auch in der Antwort von `apply_write_plan`.
- Schlägt das Speichern fehl oder lässt sich eine Änderung nicht vollständig nachprüfen, steht das ausdrücklich in der Antwort. Die Änderung wird dann nicht wiederholt.
- Geht eine Antwort verloren, nennt `bridge_status` den Plan, der angewendet, aber noch nicht gespeichert ist. Die KI kann ihn dann nachträglich speichern. Ist das Speichern gescheitert, beschreibt der Status den Weg zurück.
- Willst du jede Änderung vorher sehen, setze im Brückenfenster das Häkchen **Jede Änderung einzeln bestätigen**. Einen einzelnen Plan zeigt dir die KI auch auf Wunsch.
- Vor dem Löschen eines Anhangs fragt das Brückenfenster weiterhin immer.

### Kürzere Werkzeugliste

- 35 Planungswerkzeuge erscheinen als ein einziges, `prepare_change`. Mit allen Werkzeuggruppen ist die Liste dadurch 38 Prozent kürzer, mit `write` allein 60 Prozent. Gemessen sind Zeichen, die Tokenzahl hängt vom Modell ab.
- Die bisherigen Namen wie `prepare_field_edits` funktionieren weiterhin.
- `describe_write_schemas` erklärt jede Operation einzeln, mit Aufruf, Regeln und erlaubten Werten.

### Schnellere Antworten

- Die Brücke schaut zehnmal statt dreimal pro Sekunde nach neuen Aufträgen. Jeder Auftrag beginnt dadurch im Schnitt eine Zehntelsekunde früher.

### Vor dem Update

- Aktualisiere Add-on oder Makro und die Erweiterung gemeinsam. Unterschiedliche Versionen dürfen nicht schreiben. [So geht das Update](KI-EINRICHTUNG.md#update-und-hilfe)

## Neu in 1.2.0

Diese Version ist mit automatischen Tests und den Citavi-Programmbibliotheken geprüft, aber noch nicht in einem laufenden Citavi. Probiere Änderungen zuerst mit einem Testprojekt aus.

### Einzeln bestätigen nur auf Wunsch

- Mit der Schreibfreigabe laufen geprüfte Pläne wieder ohne Rückfrage. Wer jeden Plan zuerst sehen will, setzt im Brückenfenster das Häkchen **Jede Änderung einzeln bestätigen**. Das Fenster merkt sich die Wahl.
- Vor dem Löschen eines Anhangs, dem Aufheben einer Speichersperre und dem Schreiben mit einer ungeprüften Citavi-Version fragt das Fenster immer.
- **Bis zum Speichern** bleibt während eines angekündigten Stapels von Importen offen, aber nur für diese Importe. Jeder andere Auftrag braucht danach eine neue Freigabe.

### Weniger Tokens

- Die Werkzeugliste, die jedes Gespräch belastet, ist je nach Auswahl 13 bis 20 Prozent kürzer. Mit Schreibzugriff schrumpfen die Grundanweisungen um 41 Prozent.
- Antworten sind deutlich kürzer, im Vergleich mit erfundenen Daten bei Suchergebnissen um 38 und bei Titeldetails um 49 Prozent. Gemessen sind Zeichen, die Tokenzahl hängt vom Modell ab.
- Titeldetails nennen jede Angabe nur noch einmal. Stammt das Jahr oder die Notiz aus einem anderen Feld, nennt `empty_fields` das leere Feld.
- Umlaute stehen in Antworten als Zeichen statt als Code. Leere Felder in Listeneinträgen fehlen, ein fehlendes Feld ist leer.
- Technische Kennungen stehen nur noch bei Fehlern, beim Schreiben und in den Statusabfragen. Das lokale Protokoll behält sie.
- `list_references_full` liefert ohne Angabe 50 statt 250 Titel, mit `limit` bis 1000. `describe_write_schemas` nennt ohne Angabe die Operationen und liefert das Schema mit `operation` einzeln.

### Vor dem Update

- Aktualisiere Add-on oder Makro und die Erweiterung gemeinsam. Unterschiedliche Versionen dürfen nicht schreiben. [So geht das Update](KI-EINRICHTUNG.md#update-und-hilfe)

## Neu in 1.1.0

Diese Version ist mit automatischen Tests und den Citavi-Programmbibliotheken geprüft, aber noch nicht in einem laufenden Citavi. Probiere Änderungen zuerst mit einem Testprojekt aus.

### Du bestätigst jede Änderung

- Vor jedem Plan zeigt das Brückenfenster alle alten und neuen Werte und wartet auf deinen Klick auf **Anwenden**. Ohne Antwort ändert sich nichts. Bis zu zehn Importe erscheinen gemeinsam und brauchen eine Antwort.
- Das Fenster fragt auch, bevor ein Neuabgleich Abweichungen übernimmt oder eine Speichersperre aufhebt.
- Einen Plan mit doppelten oder unbekannten Angaben lehnt die Brücke ab, denn das Fenster könnte ihn nicht eindeutig zeigen.
- Nach jedem Auftrag sagt es, ob etwas geändert wurde, und nennt bei einem Fehler den Grund.

### Sicherer

- Eine neue Verbindung zum Cloud-Original entsteht nur mit ausdrücklicher Zustimmung. Mit einer ungeprüften Citavi-Version bleibt Schreiben gesperrt, bis du es im Fenster bestätigst.
- Ein gescheiterter Sammelplan wird ganz zurückgenommen. Nach einem gescheiterten Speichern bleibt Schreiben gesperrt, bis Citavi neu gestartet ist.
- Die Rücknahme eines Imports löscht keine später angelegten Verknüpfungen. Sie nennt Personen, Verlage und Reihen, die im Projekt bleiben.
- Der Abgleich mit der Sicherung prüft zusätzlich Textfelder, freie Felder und alle Angaben zu Personen.
- Beim Wechsel des Projekts wird der alte PDF-Textindex gelöscht.

### Genauer

- Seitenangaben behalten ihre Zählart, Randnummern bleiben Randnummern.
- BibTeX- und CSL-Importe melden, was sie nicht übernehmen. Exporte geben Dokumenttypen und Körperschaften richtig wieder und melden Kürzungen.
- DOI und ISBN werden in allen üblichen Schreibweisen als dasselbe Werk erkannt.
- Mehrspaltige PDF-Seiten liest die Suche Spalte für Spalte.
- Der Kapitelvergleich nimmt nur die Word-Datei des verbundenen Projekts an. Textkörper gilt nicht mehr als Kapitel, und nicht ausgewertete Zitate werden genannt.
- Fälligkeiten gelten nur als `JJJJ-MM-TT`.

### Einfacher

- Das Startfenster zeigt vorhandene Verbindungen zur Auswahl. Meldungen zu falschem Projekt oder Modus nennen den nächsten Schritt.
- Die Installation prüft zuerst Schreibrechte und ob Citavi geschlossen ist. Fehlt uv, erklärt Claude, wie du es einrichtest.
- Einstellungen und Fehlermeldungen der Erweiterung sind deutsch. Das Brückenfenster lässt sich mit der Tastatur bedienen und beachtet den hohen Kontrast von Windows.

### Vor dem Update

- Aktualisiere Add-on oder Makro und die Erweiterung gemeinsam. Unterschiedliche Versionen dürfen nicht schreiben. [So geht das Update](KI-EINRICHTUNG.md#update-und-hilfe)
- Titel ohne Personen erhalten beim Export einen Zitierschlüssel aus der Körperschaft, etwa `Bundesgericht2024` statt `ref2024`. Prüfe LaTeX-Dokumente, die den alten Schlüssel verwenden.
- Den PDF-Index liest `build_pdf_index` beim nächsten Aufruf neu ein.

## Änderungen in v0.9.0

### Vergleich und Speichern

Die Brücke vergleicht die Zuordnungszeilen eines Citavi-Exports anhand der ersten ID. Die Reihenfolge **innerhalb** einer Zeile bleibt verbindlich, etwa bei mehreren Autorinnen und Autoren. Hätte allein die Exportreihenfolge den Vergleich abgebrochen, meldet der vollständig geprüfte Plan `plan-target-verified-save-required`. Dann `save_project` mit demselben Plan-Hash aufrufen. Der neue Status ist keine Speicherbestätigung. Eine unvollständige Prüfung, fremde Änderungen und ungeklärte frühere Versuche bleiben gesperrt.

### Personen und Anhänge

- Mit `prepare_create_person(first_name, last_name)` eine einzelne Person planen. Nach Apply und Save die `created_person_id` für die gewünschte Rolle verwenden. Gleiche Namen werden abgewiesen. `undo-persons` prüft den ursprünglichen Beleg und schützt veränderte oder inzwischen verknüpfte Personen.
- Mit `prepare_attach_epub(reference_type, existing_id, epub_path, epub_sha256, notes)` ein EPUB aus dem Importordner an einen vorhandenen Titel anhängen. Die Notiz ist optional. Die Prüfung umfasst die ZIP-Struktur, die EPUB-Kennung und die Paketdateien. ZIP64 wird nicht unterstützt.
- Die Brücke übergibt PDF und EPUB unter dem ursprünglichen Dateinamen an Citavi. Bei lokalen Namenskollisionen bleibt eine vorhandene Datei geschützt. `data.attachment` enthält `source_bytes`, `citavi_bytes` und `size_warning`. Bei mindestens 20 % Abweichung oder fehlender Messung erscheint ein Hinweis. Gemessen wird im lokalen SDK-Cache direkt nach dem Upload. Spätere Änderungen in der Cloud und die Bildauflösung lassen sich daraus nicht ablesen.

### Aufbewahrung

Beim nächsten Start prüft die Brücke geschlossene Sitzungen desselben Projekts. Nach 48 Stunden entfernt sie nur erkannte XML-Exporte von Snapshots und Checkpoints einschließlich der Vorher- und Nachherstände beim Speichern. Die Frist gilt ab Sitzungsende und für jede einzelne Datei. Für 0.7.x und 0.8.x dient die letzte Änderung des geschlossenen Manifests als Zeitgrenze. Offene Aufträge, ungeklärte Versuche und aktuelle Planverweise verhindern das Aufräumen. Journale, Schreibpläne, RIS-Exporte, exportierte Anhänge, Archive und Sicherheitsbelege bleiben erhalten. Fehlt das Manifest einer Sitzung, entfernt die Brücke dort nichts. Wer einen Export dauerhaft braucht, kopiert ihn vor Ablauf der Frist aus dem Sitzungsordner.

### Word lesen

Die drei Word-Werkzeuge lesen auch eine einzeln per absolutem lokalem Pfad angegebene `.docx` außerhalb von `Inputs`. Die Dateigröße ist auf 128 MiB begrenzt. Netzwerkpfade, Verzeichnisumleitungen und Dateien im Brückenverzeichnis sind ausgeschlossen. Profile, Snapshots und Importdateien behalten ihre bisherigen Ordnergrenzen.

## Änderungen in v0.8.0

### Dokumententyp ändern

`prepare_change_reference_type` plant den Wechsel am vorhandenen Titel. Die ID für Word bleibt erhalten. `prepare_change_reference_type_batch(items=[…])` bündelt bis zu 25 verschiedene Titel. Der Plan prüft die Personen-IDs, den bisherigen Typ, die zulässigen Elternwerke und die vorhandenen Beiträge. Elternwerke müssen bereits existieren. Einen Typwechsel des Elternwerks selbst bitte getrennt von einem abhängigen Beitrag planen.

```json
{
  "reference_id": "11111111-1111-1111-1111-111111111111",
  "expected_type": "BookEdited",
  "target_type": "ContributionInLegalCommentary",
  "parent_reference_id": "22222222-2222-2222-2222-222222222222",
  "authors": ["33333333-3333-3333-3333-333333333333"],
  "editors": []
}
```

Ohne Angabe bleiben Elternwerk und Rollen erhalten. `parent_reference_id=""` löst das Elternwerk. Eine leere Liste leert die jeweilige Rolle. Die Reihenfolge der Personen zählt. Pro geänderter Rolle sind bis zu 100 Personen möglich. `data.type_changes[].hidden_fields` nennt vor dem Wechsel belegte Felder außerhalb der SDK-Kernfelder des Zieltyps. Die persönliche Feldanzeige in Citavi kann abweichen. Die Inhalte bleiben erhalten, sofern du sie nicht ausdrücklich änderst.

`describe_write_schemas(operation="change-reference-type")` nennt alle elf Typpaare. Für zusätzliche Felder wie Datum, Nummer und Jahr verwende `prepare_composite_plan` mit einem Schritt `change-reference-type` und anschließend `apply-batch`. Nach Prüfung der Vorschau folgen ein Apply und ein Save. Für die Rücknahme verwende `undo-relations` oder beim kombinierten Plan `undo-composite`. Beim PDF-Import unterstützt `existing_id` alle 35 SDK-Typen. Für neue Titel gilt die kleinere Liste `new_reference_types`.

### Feldänderungen und abgebrochene Pläne

Beim Typwechsel kann Citavi den Änderungszeitpunkt und den Bearbeiter des bisherigen oder neuen Elternwerks aktualisieren. Die Brücke akzeptiert diese Metadaten beim Anhängen, Lösen und Zurücknehmen des Typwechsels. Änderungen an den Inhalten des Elternwerks führen weiterhin zum Abbruch.

- Die Pakete erlauben insgesamt zehn Feldänderungen pro Plan, auch über mehrere Schritte verteilt. `CitationKey` erfordert einen eigenen Plan und die aktivierte Funktion in Citavi.
- Beim Typwechsel muss `CitationKey` unverändert bleiben. Falls Citavi dabei automatisch einen neuen BibTeX-Schlüssel erzeugt, bricht die Prüfung ab. Vor einem weiteren Schreibversuch den tatsächlichen Stand mit `compare_write_state` prüfen.
- Bei Änderungen von Werktitel oder Jahr prüft die Brücke auch die Beiträge. Ein geändertes Sortierdatum muss vor und nach der Änderung zum Elternwerk passen, auch bei ausgefülltem `Year`. Bei Kommentarbeiträgen hat ein eigenes `Date` Vorrang. Bei unerwarteten Änderungen nennt die Brücke die betroffenen Titel-IDs.
- Nach dem Abbruch eines kombinierten Plans zeigt `data.composite_steps` den Status je Schritt. Bei `open` oder `failed-or-unknown` zuerst den Iststand und die Journale prüfen. Ein früherer Plan darf nicht automatisch wiederholt werden. `sdk_dirty=false` und `upload_outcome=none` belegen keine Speicherung. Beim Vergleich zeigen `modified_shown`, `modified_omitted` und `modified_truncated` eine gekürzte Liste an.
- Für das Update die laufende Brückensitzung beenden und den MCP-Connector mit 0.9.0 neu starten. Bei `update_required` die bestehende Bindung über `setup_update` aktualisieren. Für das Add-on Citavi vor dem Austausch der DLL vollständig schließen und danach neu starten. Beim Makro genügt der Start der aktualisierten Makrodatei.

## Änderungen in v0.7.2

- Makro und Add-on prüfen beim Verbinden einen frischen, rein lesenden Statusauftrag. Erst nach Übernahme und gültiger Antwort erscheint `BEREIT`. Schlägt der Test fehl, bleibt die bisherige Aktivierung unverändert. Den Fehlercode findest du im Verbindungsordner unter `Logs` in der zugehörigen Datei mit der Endung `-stderr.log`.
- `describe_write_schemas(operation="run_pdf_import_batch")` liefert die erlaubten Felder, ihre Typen, Bedingungen und ein Beispiel. Bei ungültigen Schlüsseln nennt der Batch den nullbasierten Index und die Feldnamen. Die Vorprüfung läuft für alle Einträge vor dem ersten Schreibvorgang. Danach speichert die Brücke jeden Eintrag einzeln.
- `pdf_notes` ergänzt eine Anhangsnotiz. Den Plannamen vergibt der Batch selbst, daher gehört `name` nur zum Einzelaufruf. An vorhandene Hochschulschriften (`Thesis`) lässt sich mit `existing_id`, `pdf_path` und `pdf_sha256` ein PDF anhängen.
- Bei Änderungen an Jahr oder Auflage prüft die Brücke automatisch nachgeführte Kurztitel und Sortierdaten der direkt zugehörigen Beiträge. Manuelle Kurztitel bleiben geschützt.

## Änderungen in v0.7.0

Die geprüften Funktionen von v0.6.11 bleiben erhalten. Kurztitel sind auf 100 UTF-16-Codeeinheiten begrenzt. Wenn ein Titel und eine beteiligte Person umbenannt wurden, die Personenverknüpfungen bei automatischem Kurztitel in einem separaten Plan ändern. Nach vollständiger, überprüfter Rücknahme eines Sammelplans behält ein gültiger Archivnachweis sein ursprüngliches Ablaufdatum.
