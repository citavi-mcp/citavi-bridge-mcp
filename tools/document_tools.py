"""Render the catalogue from the registered functions without starting a session."""
from __future__ import annotations

import argparse
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INTRO = """# Alle Werkzeuge der Citavi Bridge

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

Die Tabellen nennen die technisch erforderlichen Argumente und die optionalen Namen. Je nach Operation sind weitere Kombinationen nötig. Das aktuelle Eingabeschema liefert der MCP-Client. Für Sammelaufträge hilft beispielsweise `describe_write_schemas(operation="run_pdf_import_batch")`."""
TOOLS = """Verbindung und Projekt · core
bridge_status|Projekt, Verbindungszustand und lokale Freigaben prüfen. Bei einem Neuabgleich stehen Phase, Dauer und Ergebnis unter data.rebaseline_job. PDF-Schalter unter control.pdf_read_allowed. Genannt wird nur, was nötig oder ungewöhnlich ist, mit verbose=true alles.
list_references|Titel seitenweise direkt aus Citavi lesen.
get_field|Ein freigegebenes Feld eines Titels abrufen.
export_snapshot|Den aktuellen Projektstand als private XML-Datei exportieren.
plan_word_chapters|Kapitel aus einer DOCX mit Profil und Projektstand abgleichen.
Lokaler Index · search, knowledge, analysis oder semantic
sync_index|Lokalen Suchindex aus einem Snapshot aktualisieren. Meldet, wenn das Indexschema nicht passt.
index_status|Alter und Schema des Literaturindex prüfen. Bei älterem Schema sync_index aufrufen.
Titel und Austausch · search
search_references|Im Index nach Titeln und bibliografischen Angaben suchen.
list_references_full|Titel mit ihren erfassten Feldern seitenweise im Index lesen.
get_reference_detail|Bibliografische Angaben eines Titels im Detail anzeigen.
list_project_entities|Zum Beispiel vorhandene Personen oder Verlage mit IDs ermitteln.
export_ris|Titelauswahl als RIS exportieren.
export_bibtex|Titelauswahl im BibTeX-Format ausgeben.
export_csl_json|Titeldaten als CSL-JSON für andere Zitationswerkzeuge ausgeben.
Wissen und Aufgaben · knowledge
search_knowledge_items|Erfasste Zitate und Gedanken im Index durchsuchen.
list_knowledge_items|Wissenselemente auflisten, etwa zu einem Titel.
list_categories_tree|Hierarchie der Kategorien mit IDs lesen.
list_uncategorized|Einträge ohne Kategorien finden.
list_organizer|Reihenfolge im Wissensorganisator einer Kategorie lesen.
list_tasks|Aufgaben und Bearbeitungsstand anzeigen.
list_reference_links|Verknüpfungen zwischen Titeln im Index finden.
Qualität und Word · analysis
check_project|Literaturbestand auf Auffälligkeiten prüfen.
find_duplicates|Kandidaten für Dubletten zur manuellen Kontrolle auflisten.
audit_citation_readiness|Fehlende Pflichtangaben wie bei `check_project` ermitteln. Datum und Jahr des Elternwerks zählen mit.
audit_dissertation_checklist|Bestand anhand der wissenschaftlichen Prüfliste auswerten.
list_word_placeholders|Citavi-Felder nach Titel-ID, Fussnoten-ID oder sichtbarer Nummer filtern. limit 1–500, offset ab 0. Gelöschte Verweise entfallen. ignored_notes zählt Einträge ohne eindeutigen aktiven Verweis. Seitenweise Nummern sind ohne Word-Layout unbekannt.
plan_chapter_category_diff|Kategorien nach der Word-Gliederung planen, anwenden mit make_change.
check_citability|Übergebenen Textausschnitt heuristisch auf Zitierbarkeit prüfen.
get_citation_style|Aktiven und geladene Zitationsstile abfragen.
render_bibliography|1–50 Titel als einzelne Literaturangaben mit geladenem Stil prüfen. Zeigt Kursivschrift, Kapitälchen und vom SDK gemeldete Stilfehler. Keine Ausführung eigener Stilmakros.
lookup_identifier|Bibliografische Angaben zu einer Kennung nachschlagen. Kann externe Dienste ansprechen.
Anhänge und Volltext · pdf
list_attachments|Metadaten zu Anhängen eines Titels und gegebenenfalls seines Elternwerks lesen, mit reference_ids für bis zu 50 Titel in einem Aufruf.
export_attachment|Anhang als Datei ausgeben. Erfordert PDF-Freigabe auch bei anderen Dateitypen.
build_pdf_index|Mit PDF-Freigabe lokalen Klartextindex in Etappen aufbauen. Bei more=true fortsetzen. Nach more=false verbleibende Fehler prüfen und bei Bedarf erneut aufrufen. retry_remaining zählt ausstehende Wiederholungen. OCR-Kandidaten und fehlende Anhänge prüfen.
search_all_pdfs|Indexierte Seiten durchsuchen. phrase sucht eine Wortfolge, prefix den letzten Wortanfang. Offline nur mit gesonderter Freigabe.
pdf_extract_text|Bis zu 25 Seiten mit Seitenbezeichnungen auslesen. Erfordert PDF-Freigabe.
pdf_search_text|Treffer und Textumgebung im Dokument ermitteln. Erfordert PDF-Freigabe.
Ähnlichkeit · semantic
semantic_search|Ähnliche Inhalte im lokalen Index finden.
Planen und importieren · write
make_change|Eine Änderung in einem Schritt planen, anwenden und speichern. operation und arguments wie bei prepare_change.
prepare_change|Eine Änderung planen, ohne etwas zu ändern. operation nennt eine der Operationen unten, arguments deren Argumente.
describe_write_schemas|Ohne `operation` zulässige Operationen und Feldnamen nachschlagen, mit `operation` Aufruf oder Beispiel, Schema und Regeln dieser einen Operation.
run_pdf_import_batch|Führt bis zu zehn Importe jeweils mit eigener Anwendung und Speicherung aus. Bei `confirmation=each-plan` zeigt das Brückenfenster alle gemeinsam und fragt einmal. Bei Fehlern den Bericht prüfen.
prepare_remove_attachment|Gezieltes Entfernen eines Anhangs mit expliziter Bestätigung vorbereiten.
Operationen von make_change und prepare_change · Felder und Vorlagen
prepare_write_plan|Geprüften Plan aus einer XML-Vorlage vorbereiten.
prepare_field_edit|Ein einzelnes Titelfeld ändern.
prepare_field_edits|Bis zu 50 Feldänderungen gemeinsam planen.
prepare_set_reference_periodical|Zeitschrift am Titel setzen oder lösen.
Operationen von make_change und prepare_change · Personen, Zeitschriften und Zuordnungen
prepare_create_person|Person oder Körperschaft ohne Titelverknüpfung anlegen. Neue ID nach Apply übernehmen.
prepare_edit_periodicals|Bis zu 25 Zeitschriften ändern. Jeweils periodical_id und expected_name prüfen. Annually steht für jahrgangsweise Paginierung.
prepare_create_periodical|Zeitschrift ohne Titel anlegen. Neue ID nach Apply übernehmen.
prepare_set_person_sex|Für höchstens 25 Personen die ID, den erwarteten Vollnamen und Unknown, Female, Male oder Neutral übergeben.
prepare_rename_person|Namensfelder oder Geschlecht einer Person ändern. Für sex allein beide Namen weglassen.
prepare_merge_persons|Personen zusammenführen. Optionale Entfernung der leeren Quellperson besonders prüfen.
prepare_replace_reference_persons|Personen einer Rolle in der angegebenen Reihenfolge ersetzen.
prepare_create_categories|Kategoriepfade anlegen und vorhandene Knoten wiederverwenden.
prepare_assign_categories_batch|Mehreren Titeln Kategorien zuordnen.
prepare_assign_groups_batch|Gruppenzuordnungen mehrerer Titel planen.
prepare_assign_keywords_batch|Schlagwörter mehrerer Titel zuordnen.
Operationen von make_change und prepare_change · Dokumententypen und Import
prepare_change_reference_type|Typwechsel unter Beibehaltung der Titel-ID vorbereiten.
prepare_change_reference_type_batch|Bis zu 25 Typwechsel zusammen planen.
prepare_composite_plan|Kompatible Schritte in einem prüfbaren Gesamtplan bündeln.
prepare_import_bibtex|BibTeX-Einträge nach Dublettenprüfung für den Import aufbereiten.
prepare_import_csl_json|CSL-JSON-Einträge für den Import aufbereiten.
prepare_attach_epub|EPUB mit SHA-256 an einen vorhandenen Titel anhängen.
prepare_import_record|Titel anlegen oder PDF an bestehenden Titel anhängen.
Operationen von make_change und prepare_change · Zitate, Aufgaben, Verweise und Rücknahme
prepare_create_knowledge_item|Zitat oder Gedanken anlegen. Eine PDF-Markierung erfordert PDF-Freigabe.
prepare_update_knowledge_item|Bestehendes Wissenselement ändern.
prepare_add_pdf_highlight|PDF-Markierung einem Wissenselement zuordnen. Erfordert PDF-Freigabe.
prepare_assign_keywords|Schlagwortliste eines Titels anhand der erwarteten IDs ändern.
prepare_assign_groups|Gruppenliste eines Titels anhand der erwarteten IDs ändern.
prepare_add_task|Aufgabe für die Literaturarbeit erstellen.
prepare_update_task|Aufgabe aktualisieren.
prepare_add_reference_link|Beziehung zwischen zwei bestehenden Titeln erstellen.
prepare_set_citation_style|Zitationsstil nach Prüfung des Ausgangsstils wechseln.
prepare_set_parent_reference|Einen Beitrag einem bestehenden Elternwerk zuordnen.
prepare_merge_periodicals|Zwei Zeitschriften zusammenführen. Titel-IDs bleiben erhalten.
prepare_set_reference_series|Reihe setzen, lösen oder anlegen.
prepare_undo|Rücknahme eines unterstützten Vorgangs anhand der nativen Auftrags-ID planen.
Sichern und anwenden · write
create_archive|Projektarchiv einschliesslich Anhängen erstellen. Erfordert PDF-Freigabe und Schreibfreigabe.
verify_archive_evidence|Archiv und Vergleichsstand auf einen verwendbaren Sicherheitsbeleg prüfen.
apply_write_plan|Geprüften Plan ausführen. Bei `confirmation=each-plan` und immer beim Löschen eines Anhangs fragt vorher das Brückenfenster. `user-declined` heisst nicht bestätigt und nichts geändert. Bei Uploads ist bereits eine interne SDK-Speicherung möglich.
save_project|Den angewendeten Stand mit dem gebundenen Plan-Hash speichern.
compare_write_state|Aktuellen Zustand mit dem letzten Prüfpunkt vergleichen. Bei Zuordnungen zeigen changed_sections und links die Eltern-ID sowie die Werte vorher und nachher.
rebaseline_write_state|Ohne Pfad mit PDF- und Schreibfreigabe die Sicherung mit Anhängen im Hintergrund starten. Bei running mit bridge_status abfragen. Der Start allein bestätigt keinen Neuabgleich. Vor dem Aufheben einer Speichersperre fragt das Brückenfenster immer, bei Abweichungen nur mit `confirmation=each-plan`.
Einrichtung · Standardhost und Einrichtungsmodus
setup_status|Bindung, verfügbaren Modus und nötige Updates ermitteln.
setup_rebind|Bindung oder Modus ausdrücklich ändern. Für den Originalmodus ist eine zusätzliche Bestätigung nötig.
Erstinstallation und Update · Einrichtungsmodus
setup_initialize|Cloud- oder lokales Projekt verbinden. use_selection=true übernimmt die Auswahl aus Citavi nur lesend. Lokal alternativ project_path und LocalReadOnly oder LocalWrites (experimentell, nur mit einer Kopie des Projekts) mit ausdrücklicher Bestätigung. CloudOriginalWrites verlangt confirm_original_writes=true.
setup_update|Bestehende Verbindung auf das installierte Kit aktualisieren."""


def render(root: Path = ROOT) -> str:
    signatures = {}
    for module in ("server", "guided_setup"):
        tree = ast.parse((root / "src" / "citavi_bridge_mcp" / (module + ".py")).read_text(encoding="utf-8-sig"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.AsyncFunctionDef):
                continue
            for deco in node.decorator_list:
                if not isinstance(deco, ast.Call) or ast.unparse(deco.func) not in ("register", "server.tool"):
                    continue
                name = ast.literal_eval(deco.args[0] if deco.args else next(k.value for k in deco.keywords if k.arg == "name"))
                args = node.args
                keys = [a.arg for a in args.args]
                split = len(keys) - len(args.defaults)
                required, optional = keys[:split], keys[split:]
                for arg, default in zip(args.kwonlyargs, args.kw_defaults):
                    (required if default is None else optional).append(arg.arg)
                signatures.setdefault(name, (required, optional))

    def fmt(names):
        return ", ".join(f"`{n}`" for n in names) or "–"

    rows = [INTRO]
    for line in TOOLS.splitlines():
        if "|" not in line:
            rows.extend(["", "## " + line, "", "| Werkzeug | Zweck | Pflicht | Optional |", "| --- | --- | --- | --- |"])
            continue
        name, description = line.split("|", 1)
        required, optional = signatures.pop(name)
        rows.append(f"| `{name}` | {description} | {fmt(required)} | {fmt(optional)} |")
    if signatures:
        raise ValueError(f"Undocumented tools: {sorted(signatures)}")
    return "\n".join(rows) + "\n"


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--check", action="store_true")
    path = ROOT / "docs" / "WERKZEUGE.md"
    if cli.parse_args().check:
        if render() != path.read_text(encoding="utf8"):
            raise SystemExit("Refresh docs/WERKZEUGE.md using tools/document_tools.py")
    else:
        path.write_text(render(), encoding="utf8", newline="\n")
