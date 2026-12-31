# Alle Werkzeuge der Citavi Bridge

[Start](../README.md) · [Installation](../AGENTS.md) · [Sicherheitsgrenzen](ZUGRIFF.md)

Der laufende Host zeigt standardmässig neun Werkzeuge, mit `all-readonly` insgesamt 42 und mit `all-readonly,write` 53. Ob geschrieben werden darf, entscheidet bei jedem Aufruf der Modus der Verbindung. `all` bleibt lesend. Die 35 Planungswerkzeuge unter **Operationen von make_change und prepare_change** stehen nicht einzeln in der Werkzeugliste, damit sie nicht jedes Gespräch belasten. Aufgerufen werden sie über `make_change` oder `prepare_change`, zum Beispiel mit `operation="rename_person"`. Ihre eigenen Namen funktionieren weiterhin. Die Werkzeugliste ist vor und nach der Einrichtung dieselbe. Bis die Verbindung eingerichtet und auf dem Stand der Erweiterung ist, antworten die Betriebswerkzeuge `setup-required` und nennen den nächsten Schritt.

## Drei Einstiege

| Vorhaben | Ablauf |
| --- | --- |
| Literatur finden | `bridge_status` → `index_status` → bei Bedarf `sync_index` → `search_references` → `get_reference_detail` |
| Ein PDF durchsuchen | `list_attachments` → PDF-Freigabe im Brückenfenster prüfen → `pdf_search_text` mit Titel-ID, Anhangs-ID und Suchwort → Freigabe wieder ausschalten |
| Personen zuordnen | `list_project_entities` → bei fehlender Person `make_change` mit `create_person` → zurückgegebene ID mit `make_change` und `replace_reference_persons` dem Titel zuordnen |

**Schreiben** benötigt `write`, einen schreibfähigen Verbindungsmodus und eine lokale Freigabe. `make_change` plant, wendet an und speichert eine Änderung in einem Aufruf, ohne nachzufragen. Soll der Plan zuerst nur gezeigt werden, plant `prepare_change`, erst `apply_write_plan` führt ihn aus, und `save_project` speichert danach mit demselben Hash. `run_pdf_import_batch` importiert bis zu zehn PDFs in einem Aufruf. `describe_write_schemas(operation="rename_person")` nennt Aufruf, Regeln und erlaubte Werte einer Operation. Ist im Brückenfenster **Jede Änderung einzeln bestätigen** gesetzt, zeigt es vorher alle alten und neuen Werte und wartet bis zu zwei Minuten auf die Person. Vor dem Löschen eines Anhangs fragt es immer. `setup_rebind` kann die lokale Konfiguration auch bei einer Leseverbindung ändern.

**PDF-Schutz** wirkt ab 0.10.0 in Citavi. Die Werkzeuggruppe `pdf` allein gestattet keinen Zugriff. Bei `pdf-read-disabled` die Entscheidung der Person am Bildschirm respektieren. Bereits in Citavi erfasste Zitate, Notizen, Metadaten und lokale Kopien sind separat zu schützen.

Die Tabellen nennen die technisch erforderlichen Argumente und die optionalen Namen. Je nach Operation sind weitere Kombinationen nötig. Das aktuelle Eingabeschema liefert der MCP-Client. Für Sammelaufträge hilft beispielsweise `describe_write_schemas(operation="run_pdf_import_batch")`.

## Verbindung und Projekt · core

| Werkzeug | Zweck | Pflicht | Optional |
| --- | --- | --- | --- |
| `bridge_status` | Projekt, Verbindungszustand und lokale Freigaben prüfen. Bei einem Neuabgleich stehen Phase, Dauer und Ergebnis unter data.rebaseline_job. PDF-Schalter unter control.pdf_read_allowed. Genannt wird nur, was nötig oder ungewöhnlich ist, mit verbose=true alles. | – | `verbose` |
| `list_references` | Titel seitenweise direkt aus Citavi lesen. | – | `offset`, `limit` |
| `get_field` | Ein freigegebenes Feld eines Titels abrufen. | `reference_id`, `field` | – |
| `export_snapshot` | Den aktuellen Projektstand als private XML-Datei exportieren. | – | `name` |
| `plan_word_chapters` | Kapitel aus einer DOCX mit Profil und Projektstand abgleichen. | `word_path`, `profile_path` | `snapshot_path` |

## Lokaler Index · search, knowledge, analysis oder semantic

| Werkzeug | Zweck | Pflicht | Optional |
| --- | --- | --- | --- |
| `sync_index` | Lokalen Suchindex aus einem Snapshot aktualisieren. Meldet, wenn das Indexschema nicht passt. | – | `snapshot_path` |
| `index_status` | Alter und Schema des Literaturindex prüfen. Bei älterem Schema sync_index aufrufen. | – | – |

## Titel und Austausch · search

| Werkzeug | Zweck | Pflicht | Optional |
| --- | --- | --- | --- |
| `search_references` | Im Index nach Titeln und bibliografischen Angaben suchen. | – | `query`, `author`, `year`, `reference_type`, `category`, `keyword`, `group`, `limit`, `offset` |
| `list_references_full` | Titel mit ihren erfassten Feldern seitenweise im Index lesen. | – | `fields`, `filter`, `limit`, `offset`, `refresh` |
| `get_reference_detail` | Bibliografische Angaben eines Titels im Detail anzeigen. | `reference_id` | – |
| `list_project_entities` | Zum Beispiel vorhandene Personen oder Verlage mit IDs ermitteln. | `kind` | `query`, `limit`, `offset`, `source` |
| `export_ris` | Titelauswahl als RIS exportieren. | – | `name`, `reference_ids` |
| `export_bibtex` | Titelauswahl im BibTeX-Format ausgeben. | – | `reference_ids`, `limit`, `save_name` |
| `export_csl_json` | Titeldaten als CSL-JSON für andere Zitationswerkzeuge ausgeben. | – | `reference_ids`, `limit`, `save_name` |

## Wissen und Aufgaben · knowledge

| Werkzeug | Zweck | Pflicht | Optional |
| --- | --- | --- | --- |
| `search_knowledge_items` | Erfasste Zitate und Gedanken im Index durchsuchen. | – | `query`, `reference_id`, `category`, `quotation_type`, `limit`, `offset` |
| `list_knowledge_items` | Wissenselemente auflisten, etwa zu einem Titel. | – | `reference_id`, `thoughts`, `offset`, `limit` |
| `list_categories_tree` | Hierarchie der Kategorien mit IDs lesen. | – | `source` |
| `list_uncategorized` | Einträge ohne Kategorien finden. | – | `kind`, `limit`, `offset` |
| `list_organizer` | Reihenfolge im Wissensorganisator einer Kategorie lesen. | `category_id` | – |
| `list_tasks` | Aufgaben und Bearbeitungsstand anzeigen. | – | `query`, `limit`, `offset`, `source` |
| `list_reference_links` | Verknüpfungen zwischen Titeln im Index finden. | – | `query`, `limit`, `offset`, `source` |

## Qualität und Word · analysis

| Werkzeug | Zweck | Pflicht | Optional |
| --- | --- | --- | --- |
| `check_project` | Literaturbestand auf Auffälligkeiten prüfen. | – | `categories`, `limit`, `refresh` |
| `find_duplicates` | Kandidaten für Dubletten zur manuellen Kontrolle auflisten. | – | `source`, `reference_id`, `limit` |
| `audit_citation_readiness` | Fehlende Pflichtangaben wie bei `check_project` ermitteln. Datum und Jahr des Elternwerks zählen mit. | – | `limit` |
| `audit_dissertation_checklist` | Bestand anhand der wissenschaftlichen Prüfliste auswerten. | – | – |
| `list_word_placeholders` | Citavi-Felder nach Titel-ID, Fussnoten-ID oder sichtbarer Nummer filtern. limit 1–500, offset ab 0. Gelöschte Verweise entfallen. ignored_notes zählt Einträge ohne eindeutigen aktiven Verweis. Seitenweise Nummern sind ohne Word-Layout unbekannt. | `word_path` | `max_level`, `only_with_suffix_or_prefix`, `reference_id`, `footnote_id`, `footnote_number`, `footnotes_only`, `limit`, `offset` |
| `plan_chapter_category_diff` | Kategorien nach der Word-Gliederung planen, anwenden mit make_change. | `word_path` | `max_level`, `numbered`, `uncited_category` |
| `check_citability` | Übergebenen Textausschnitt heuristisch auf Zitierbarkeit prüfen. | `full_text`, `passage` | – |
| `get_citation_style` | Aktiven und geladene Zitationsstile abfragen. | – | `limit` |
| `render_bibliography` | 1–50 Titel als einzelne Literaturangaben mit geladenem Stil prüfen. Zeigt Kursivschrift, Kapitälchen und vom SDK gemeldete Stilfehler. Keine Ausführung eigener Stilmakros. | `reference_ids`, `style_id` | – |
| `lookup_identifier` | Bibliografische Angaben zu einer Kennung nachschlagen. Kann externe Dienste ansprechen. | `identifier` | `identifier_type` |

## Anhänge und Volltext · pdf

| Werkzeug | Zweck | Pflicht | Optional |
| --- | --- | --- | --- |
| `list_attachments` | Metadaten zu Anhängen eines Titels und gegebenenfalls seines Elternwerks lesen, mit reference_ids für bis zu 50 Titel in einem Aufruf. | – | `reference_id`, `reference_ids`, `allow_linked` |
| `export_attachment` | Anhang als Datei ausgeben. Erfordert PDF-Freigabe auch bei anderen Dateitypen. | `reference_id`, `location_id` | `name`, `trigger_cache`, `allow_linked` |
| `build_pdf_index` | Mit PDF-Freigabe lokalen Klartextindex in Etappen aufbauen. Bei more=true fortsetzen. Nach more=false verbleibende Fehler prüfen und bei Bedarf erneut aufrufen. retry_remaining zählt ausstehende Wiederholungen. OCR-Kandidaten und fehlende Anhänge prüfen. | – | `max_pages` |
| `search_all_pdfs` | Indexierte Seiten durchsuchen. phrase sucht eine Wortfolge, prefix den letzten Wortanfang. Offline nur mit gesonderter Freigabe. | `query` | `phrase`, `prefix`, `title`, `reference_type`, `limit`, `offset`, `offline` |
| `pdf_extract_text` | Bis zu 25 Seiten mit Seitenbezeichnungen auslesen. Erfordert PDF-Freigabe. | `reference_id`, `location_id` | `start_page`, `end_page`, `allow_linked`, `include_lines`, `merge_margin_numbers` |
| `pdf_search_text` | Treffer und Textumgebung im Dokument ermitteln. Erfordert PDF-Freigabe. | `reference_id`, `location_id`, `query` | `start_page`, `end_page`, `limit`, `allow_linked` |

## Ähnlichkeit · semantic

| Werkzeug | Zweck | Pflicht | Optional |
| --- | --- | --- | --- |
| `semantic_search` | Ähnliche Inhalte im lokalen Index finden. | `query` | `scope`, `limit` |

## Planen und importieren · write

| Werkzeug | Zweck | Pflicht | Optional |
| --- | --- | --- | --- |
| `make_change` | Eine Änderung in einem Schritt planen, anwenden und speichern. operation und arguments wie bei prepare_change. | `operation`, `arguments` | – |
| `prepare_change` | Eine Änderung planen, ohne etwas zu ändern. operation nennt eine der Operationen unten, arguments deren Argumente. | `operation`, `arguments` | – |
| `describe_write_schemas` | Ohne `operation` zulässige Operationen und Feldnamen nachschlagen, mit `operation` Aufruf oder Beispiel, Schema und Regeln dieser einen Operation. | – | `operation` |
| `run_pdf_import_batch` | Führt bis zu zehn Importe jeweils mit eigener Anwendung und Speicherung aus. Bei `confirmation=each-plan` zeigt das Brückenfenster alle gemeinsam und fragt einmal. Bei Fehlern den Bericht prüfen. | `items` | `archive_evidence_path` |
| `prepare_remove_attachment` | Gezieltes Entfernen eines Anhangs mit expliziter Bestätigung vorbereiten. | `reference_id`, `location_id`, `expected_uri`, `confirm_delete` | `expected_sha256`, `name` |

## Operationen von make_change und prepare_change · Felder und Vorlagen

| Werkzeug | Zweck | Pflicht | Optional |
| --- | --- | --- | --- |
| `prepare_write_plan` | Geprüften Plan aus einer XML-Vorlage vorbereiten. | `proposal_xml` | `name` |
| `prepare_field_edit` | Ein einzelnes Titelfeld ändern. | `reference_id`, `field`, `value` | `name` |
| `prepare_field_edits` | Bis zu 50 Feldänderungen gemeinsam planen. | `edits` | `name` |
| `prepare_set_reference_periodical` | Zeitschrift am Titel setzen oder lösen. | `reference_id`, `periodical_id` | `name` |

## Operationen von make_change und prepare_change · Personen, Zeitschriften und Zuordnungen

| Werkzeug | Zweck | Pflicht | Optional |
| --- | --- | --- | --- |
| `prepare_create_person` | Person oder Körperschaft ohne Titelverknüpfung anlegen. Neue ID nach Apply übernehmen. | `last_name` | `first_name`, `is_organization`, `abbreviation`, `name` |
| `prepare_edit_periodicals` | Bis zu 25 Zeitschriften ändern. Jeweils periodical_id und expected_name prüfen. Annually steht für jahrgangsweise Paginierung. | `items` | `maximum_affected_references`, `name` |
| `prepare_create_periodical` | Zeitschrift ohne Titel anlegen. Neue ID nach Apply übernehmen. | `name` | `standard_abbreviation`, `user_abbreviation_1`, `user_abbreviation_2`, `issn`, `eissn`, `pagination` |
| `prepare_set_person_sex` | Für höchstens 25 Personen die ID, den erwarteten Vollnamen und Unknown, Female, Male oder Neutral übergeben. | `items` | `maximum_affected_references`, `name` |
| `prepare_rename_person` | Namensfelder oder Geschlecht einer Person ändern. Für sex allein beide Namen weglassen. | `person_id` | `first_name`, `last_name`, `sex`, `middle_name`, `prefix`, `suffix`, `abbreviation`, `is_organization`, `maximum_affected_references`, `name` |
| `prepare_merge_persons` | Personen zusammenführen. Optionale Entfernung der leeren Quellperson besonders prüfen. | `source_person_id`, `target_person_id` | `maximum_affected_references`, `delete_empty_source`, `name` |
| `prepare_replace_reference_persons` | Personen einer Rolle in der angegebenen Reihenfolge ersetzen. | `reference_id`, `role`, `person_ids` | `maximum_affected_references`, `name` |
| `prepare_create_categories` | Kategoriepfade anlegen und vorhandene Knoten wiederverwenden. | `paths` | `name` |
| `prepare_assign_categories_batch` | Mehreren Titeln Kategorien zuordnen. | `assignments` | `name` |
| `prepare_assign_groups_batch` | Gruppenzuordnungen mehrerer Titel planen. | `assignments` | `name` |
| `prepare_assign_keywords_batch` | Schlagwörter mehrerer Titel zuordnen. | `assignments` | `name` |

## Operationen von make_change und prepare_change · Dokumententypen und Import

| Werkzeug | Zweck | Pflicht | Optional |
| --- | --- | --- | --- |
| `prepare_change_reference_type` | Typwechsel unter Beibehaltung der Titel-ID vorbereiten. | `reference_id`, `expected_type`, `target_type` | `parent_reference_id`, `authors`, `editors`, `collaborators`, `name` |
| `prepare_change_reference_type_batch` | Bis zu 25 Typwechsel zusammen planen. | `items` | `name` |
| `prepare_composite_plan` | Kompatible Schritte in einem prüfbaren Gesamtplan bündeln. | `steps` | `name` |
| `prepare_import_bibtex` | BibTeX-Einträge nach Dublettenprüfung für den Import aufbereiten. | `bibtex` | `allow_duplicates`, `name` |
| `prepare_import_csl_json` | CSL-JSON-Einträge für den Import aufbereiten. | `csl_json` | `allow_duplicates`, `name` |
| `prepare_attach_epub` | EPUB mit SHA-256 an einen vorhandenen Titel anhängen. | `reference_type`, `existing_id`, `epub_path`, `epub_sha256` | `notes`, `name` |
| `prepare_import_record` | Titel anlegen oder PDF an bestehenden Titel anhängen. | `reference_type` | `fields`, `authors`, `editors`, `publisher`, `periodical`, `periodical_issn`, `series`, `parent_reference_id`, `parent_expected_title`, `parent_expected_isbn`, `pdf_path`, `pdf_sha256`, `pdf_notes`, `existing_id`, `metadata_only`, `allow_new_despite`, `allow_new_reason`, `name` |

## Operationen von make_change und prepare_change · Zitate, Aufgaben, Verweise und Rücknahme

| Werkzeug | Zweck | Pflicht | Optional |
| --- | --- | --- | --- |
| `prepare_create_knowledge_item` | Zitat oder Gedanken anlegen. Eine PDF-Markierung erfordert PDF-Freigabe. | – | `kind`, `reference_id`, `core_statement`, `text`, `quotation_type`, `page_range`, `category_ids`, `keyword_ids`, `group_ids`, `allow_duplicate`, `name` |
| `prepare_update_knowledge_item` | Bestehendes Wissenselement ändern. | `knowledge_item_id` | `expected_text`, `text`, `expected_core_statement`, `core_statement`, `expected_page_range`, `page_range`, `name` |
| `prepare_add_pdf_highlight` | PDF-Markierung einem Wissenselement zuordnen. Erfordert PDF-Freigabe. | `knowledge_item_id`, `location_id` | `page`, `color`, `quads`, `search_text`, `match_index`, `allow_multiple`, `allow_linked`, `expected_pdf_sha256`, `name` |
| `prepare_assign_keywords` | Schlagwortliste eines Titels anhand der erwarteten IDs ändern. | `reference_id`, `expected_ids`, `target_ids` | `allow_clear`, `name` |
| `prepare_assign_groups` | Gruppenliste eines Titels anhand der erwarteten IDs ändern. | `reference_id`, `expected_ids`, `target_ids` | `allow_clear`, `name` |
| `prepare_add_task` | Aufgabe für die Literaturarbeit erstellen. | `task_name` | `reference_id`, `notes`, `due_date`, `importance`, `state`, `assigned_to`, `name` |
| `prepare_update_task` | Aufgabe aktualisieren. | `task_id` | `expected_name`, `task_name`, `expected_state`, `state`, `expected_importance`, `importance`, `expected_notes`, `notes`, `name` |
| `prepare_add_reference_link` | Beziehung zwischen zwei bestehenden Titeln erstellen. | `source_reference_id`, `target_reference_id` | `notes`, `relation_type`, `allow_duplicate`, `name` |
| `prepare_set_citation_style` | Zitationsstil nach Prüfung des Ausgangsstils wechseln. | `expected_style_id`, `target_style_id` | `name` |
| `prepare_set_parent_reference` | Einen Beitrag einem bestehenden Elternwerk zuordnen. | `reference_id`, `parent_reference_id` | `maximum_affected_references`, `name` |
| `prepare_merge_periodicals` | Zwei Zeitschriften zusammenführen. Titel-IDs bleiben erhalten. | `source_id`, `target_id` | `maximum_affected_references`, `name` |
| `prepare_set_reference_series` | Reihe setzen, lösen oder anlegen. | `reference_id` | `series_title_id`, `series_title_name`, `name` |
| `prepare_undo` | Rücknahme eines unterstützten Vorgangs anhand der nativen Auftrags-ID planen. | `undo_operation`, `undo_request_id` | `original_session_token`, `name` |

## Sichern und anwenden · write

| Werkzeug | Zweck | Pflicht | Optional |
| --- | --- | --- | --- |
| `create_archive` | Projektarchiv einschliesslich Anhängen erstellen. Erfordert PDF-Freigabe und Schreibfreigabe. | – | – |
| `verify_archive_evidence` | Archiv und Vergleichsstand auf einen verwendbaren Sicherheitsbeleg prüfen. | – | `archive_path`, `snapshot_or_plan_path`, `output_path` |
| `apply_write_plan` | Geprüften Plan ausführen. Bei `confirmation=each-plan` und immer beim Löschen eines Anhangs fragt vorher das Brückenfenster. `user-declined` heisst nicht bestätigt und nichts geändert. Bei Uploads ist bereits eine interne SDK-Speicherung möglich. | `plan_path`, `expected_plan_sha256` | `archive_evidence_path` |
| `save_project` | Den angewendeten Stand mit dem gebundenen Plan-Hash speichern. | `plan_sha256` | `archive_evidence_path` |
| `compare_write_state` | Aktuellen Zustand mit dem letzten Prüfpunkt vergleichen. Bei Zuordnungen zeigen changed_sections und links die Eltern-ID sowie die Werte vorher und nachher. | – | – |
| `rebaseline_write_state` | Ohne Pfad mit PDF- und Schreibfreigabe die Sicherung mit Anhängen im Hintergrund starten. Bei running mit bridge_status abfragen. Der Start allein bestätigt keinen Neuabgleich. Vor dem Aufheben einer Speichersperre fragt das Brückenfenster immer, bei Abweichungen nur mit `confirmation=each-plan`. | – | `archive_evidence_path`, `clear_permanent_save_block`, `keep_previous_archives` |

## Einrichtung · Standardhost und Einrichtungsmodus

| Werkzeug | Zweck | Pflicht | Optional |
| --- | --- | --- | --- |
| `setup_status` | Bindung, verfügbaren Modus und nötige Updates ermitteln. | – | `verbose` |
| `setup_rebind` | Bindung oder Modus ausdrücklich ändern. Für den Originalmodus ist eine zusätzliche Bestätigung nötig. | `cloud_id`, `project_name` | `write_mode`, `confirm_original_writes` |

## Erstinstallation und Update · Einrichtungsmodus

| Werkzeug | Zweck | Pflicht | Optional |
| --- | --- | --- | --- |
| `setup_initialize` | Cloud- oder lokales Projekt verbinden. use_selection=true übernimmt die Auswahl aus Citavi nur lesend. Lokal alternativ project_path und LocalReadOnly oder LocalWrites (experimentell, nur mit einer Kopie des Projekts) mit ausdrücklicher Bestätigung. CloudOriginalWrites verlangt confirm_original_writes=true. | – | `project_name`, `use_selection`, `cloud_id`, `write_mode`, `project_path`, `confirm_local_writes`, `confirm_original_writes` |
| `setup_update` | Bestehende Verbindung auf das installierte Kit aktualisieren. | – | – |
