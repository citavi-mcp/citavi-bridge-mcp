> Historischer Entwicklungsstand. Für die aktuelle Version gelten die [Installationsanleitung](KI-EINRICHTUNG.md), die [Zugriffsregeln](ZUGRIFF.md) und der [Werkzeugkatalog](WERKZEUGE.md).

# Teststand MCP 0.3.0 (Finales Release – vollständige Phase-2-Live-Abnahme & 8-Runden-Codex-GO) – 8. Dezember 2026

Finales Release **`0.3.0`** auf Basis des vollständig abgenommenen `mcp-0.3.0-rc18`-Stands (gebunden an `bruecke-10.1-rc15-rc18.1`, Commit `7eda17fa2291bc57a8af5d393bb8e62f4e8b0a41`, Makro-`implementationVersion="10.1-rc15"`):
- **Adversariales Code- & Paket-Review (8 Runden):** Alle Befunde geschlossen, finales `GO` auf Code, Tests und `.mcpb`-Artefakt.
- **Vollständige Live-Abnahme gegen Citavi 7 Cloud (synthetische Testmatrix, 55 Titel, D1–D8):**
  - **D1:** `prepare_field_edit` + Apply + Save + Cross-Session `compare_write_state` + Cross-Session `prepare_undo` + Apply + Save.
  - **D2:** `rebaseline_write_state` + `prepare_assign_groups` + Save + `sync_index`.
  - **D3:** `add-task` + `update-task` + Save.
  - **D4a + D7:** `list_attachments`, `pdf_extract_text`, `pdf_search_text`, `create-knowledge-item` + gelbe PDF-Markierung (`highlight_diff_verified=true`) + Save.
  - **D4b:** `update-knowledge-item` (`coreStatement` & `text` aktualisiert, Highlight erhalten, `diff_verified=true`, `highlight_diff_verified=true`) + Save + im Index verifiziert.
  - **D5:** `add-reference-link` + Save + `list_reference_links` (`total=1`).
  - **D6a + D6b:** `replace-reference-persons` + `assign-categories` + Save + `get_reference_detail` verifiziert.
  - **D8:** `import-record` mit Cloud-PDF-Upload (`sdk_save_during_apply=true`, `sdk_upload_save_count=1`, `upload_outcome=completed-sdk-observed`, `diff_verified=true`) + separates `save_project` + `pdf_extract_text` live aus der hochgeladenen Cloud-PDF verifiziert.
  - **Live-Fail-Closed-Nachweise:** Archiv-Inhalts- und Tabellenabgleich (`KnowledgeItem`-Anzahl, `KnowledgeItem`-Ausgangstext, `ReferenceCategory`-Anzahl), Session-Wechsel (`path-outside-configured-roots` vor Übergabe) sowie Fehler-Erholung (`compare_write_state`: `exact-after-failed-attempt`, `sdk_dirty=false`).
  - **Index & Health:** `sync_index` (`:memory:` + `conn.serialize()`) & `check_project(refresh=true)` (`coverage_complete=true`).
- **KI-Assistenten-Anleitung:** Neuer Copy-Paste-Setup-Prompt unter `docs/KI-EINRICHTUNG.md`.

---

# Teststand MCP 0.3.0-rc9 (Geführtes Zero-Copy-Setup & Kit-Update direkt in Claude Desktop `.mcpb`) – 4. Dezember 2026

Komfort-Erweiterung auf Basis des freigegebenen `mcp-0.3.0-rc8`-Stands (unter voller Wahrung aller Schutzgrenzen und AP-15-Startprüfungen):
- **Geführter Setup-Modus im `.mcpb`-Paket (`guided_setup.py`, `host_adapter.py`, `desktop/launch.cjs`, `desktop/manifest.template.json`):**
  - `desktop/manifest.template.json` ergänzt optionales `toolsets` (`user_config`) und dokumentiert, dass `connection_folder` komplett leer sein darf.
  - `desktop/launch.cjs` reicht optional `--toolsets` an `CITAVI_MCP_TOOLSETS` weiter und setzt `CITAVI_MCP_ALLOW_SETUP=1` sowie `CITAVI_UV_EXECUTABLE`.
  - `host_adapter.resolve_startup(..., allow_setup=True)` startet bei leerem Ordner (`needs_initialization`) oder veralteter `kit_id` nach `.mcpb`-Update (`update_required`) den geführten Einrichtungs-Server (`setup_status`, `setup_initialize`, `setup_update`, `bridge_status`), während beschädigte `machine.json`, `LocalTest` und unterbrochene `setup-transaction.json` weiterhin hart fehlschlagen (`exit 2`). Ohne `--allow-setup` / `CITAVI_MCP_ALLOW_SETUP=1` bleibt AP-15 100 % unverändert.
  - `setup_initialize` akzeptiert rohe Cloud-ID, `cloud:<id>` oder Citavi-Web-URL, lehnt `LocalTest`/Umbiegen bestehender Ordner ab, erzeugt `machine.json`, `Citavi-Verbinden.cs` und `Python-Umgebung` (ohne das laufende `Desktop-Python` anzutasten) direkt am Zielort und liefert fertige deutsche Schritt-für-Schritt-Anweisungen.
- **Verifikation (`mcp-0.3.0-rc9`):** **290 / 290 Python-Tests** (`0` Fehler, `0` übersprungen), **19 Desktop-Tests** (`18` bestanden, `1` Windows-Symlink-Skip, `0` Fehler), **5 / 5 Node-Launcher-Tests** (`0` Fehler) = **313 bestanden / 314 gesamt**, `tools/build.py --bridge-repo ../citavi-file-bridge` (`bruecke-10.1`, `0` Privatdaten-Treffer).

---

# Teststand MCP 0.3.0-rc8 (Schließung aller 2 P2- und 1 P3-Wiederanlauf-Befunde aus dem RC7-Nachreview) – 4. Dezember 2026

Alle **3 verbleibenden Wiederanlauf-Befunde** (P2-A, P2-B, P3-C) aus dem unabhängigen Nachreview zu `mcp-0.3.0-rc7` (`Pruefprotokoll-RC7.txt`) sind geschlossen und durch `tests/test_rc8_review_regressions.py` sowie erweiterte Prüfungen in `tests/test_rc4_review_regressions.py` abgesichert:
- **P2-A (Sperrgeschützte Host-Journalprüfung ohne TOCTOU-Race):** `src/citavi_bridge_mcp/setup_tx.py` (`check_and_read_machine_locked`, genutzt von `host_adapter.machine_settings` und `bootstrap.activate`) erwirbt `setup.lock` **vor** dem Lesen von `setup-transaction.json`, liest den aktuellen Journalzustand darunter neu, bereinigt nur bestätigte/zurückgerollte Transaktionen über die gemeinsame Bereinigungsroutine und liest `machine.json` unter derselben gehaltenen Sperre. Bei `state="in_progress"`, korruptem Journal oder fehlender Sperre bricht der Start fail-closed ab (`interrupted-setup-transaction`), ohne jemals ein neueres Journal zu löschen.
- **P2-B (Idempotenter Rollback über dauerhaften Zustand `rolled_back`):** `rollback_transaction_locked` (`setup_tx.py`) stellt alle Verbindungsdateien und beide Python-Umgebungen vollständig wieder her und schreibt **vor** dem Löschen irgendeiner Sicherung atomar `state="rolled_back"` nach `setup-transaction.json`. Ein Prozessabbruch während der Rückabwicklung oder nach jedem einzelnen Bereinigungsschritt wird bei wiederholtem `setup.py recover` sauber und idempotent abgeschlossen.
- **P3-C (Wiederholbare Bereinigung gesperrter Sicherungen & saubere Vorbereitungsfehler):** `cleanup_tx_artifacts_locked` löscht `setup-transaction.json` ausschließlich dann, wenn alle `.setup-tx-*`- und `.rollback-*`-Ordner tatsächlich entfernt wurden; bei unter Windows gesperrten Sicherungsdateien bleibt der bestätigte/zurückgerollte Terminalzustand mit `cleanup_pending` erhalten (kein Rückrollen bestätigter Kits) und wird nach Freigabe beim nächsten `recover`/Start bereinigt. Schlägt die Sicherungsvorbereitung vor Anlage des Journals fehl (z. B. gesperrtes Makro), räumt `_transactional_setup` den eigenen `.setup-tx-*`-Ordner sofort auf.
- **Verifikation (`mcp-0.3.0-rc8`):** **287 / 287 Python-Tests** (`0` Fehler, `0` übersprungen), **19 Desktop-Tests** (`18` bestanden, `1` begründeter Windows-Symlink-Skip, `0` Fehler), **4 / 4 Node-Launcher-Tests** (`0` Fehler) = **309 bestanden / 310 gesamt**, `tools/build.py --bridge-repo ../citavi-file-bridge` (`bruecke-10.1`, `0` Privatdaten-Treffer), sowie verifiziert gegen `rc7audit/recovery.py` und `rc7audit/startup.py`.

---

# Teststand MCP 0.3.0-rc7 (Schließung von 9/10 RC6-Befunden; P2-6-Randfälle in RC8 abgeschlossen) – 3. Dezember 2026

Alle **10 Befunde** aus dem unabhängigen Gesamt-Audit zu `mcp-0.3.0-rc6` (`Pruefprotokoll-RC6.txt`) sind geschlossen und durch `tests/test_rc7_review_regressions.py` abgesichert:
- **P1-1 (Explizites Token `write` erforderlich):** `parse_toolsets` (`toolsets.py`) erweitert weder über `all-readonly` noch über `all` das Schreib-Toolset; Schreibwerkzeuge werden ausschließlich mit explizitem Token `write` und zugelassenem Cloud-Schreibmodus registriert (vollständige Matrix getestet).
- **P1-2 (Interne SDK-Saves bei PDF-Import sichtbar):** `prepare_write_plan` (`write_transport.py`) liest `sdkSaveDuringApply` direkt aus dem erzeugten Plan und meldet `sdk_save_during_apply` + deutschen Warnhinweis vor `apply_write_plan`. `apply_write_plan` trennt `sdk_upload_save_count`, `upload_outcome` und `requires_final_save` (`bridge_state`, `remoteVerified=false`) und erhält unbekannte Ausgänge auch bei abgebrochenen Uploads (`ok="false"` / Timeout).
- **P2-1 (Verifikationsumfang & native Journal-ID):** `apply_write_plan` reicht `diff_verified`, `highlight_diff_verified`, `verification_scope`, `verification_warnings` (inkl. unbekanntem Status) sowie `native_request_id` (direkt nutzbar für `prepare_undo`) typisiert weiter.
- **P2-2 (Ehrliches Desktop-Manifest):** `desktop/manifest.template.json` / `manifest.json` behalten die Paket-ID `citavi-file-bridge-readonly` für abwärtskompatible Updates, benennen aber `display_name` (`Citavi Bridge (Read-Only Default)`), `description`, `long_description` und `tools_generated: true` präzise passend zu Standard-Lesekern + optionalen Toolsets.
- **P2-3 (`KnowledgeItemCategories` mit `:position` & Schema v2):** `_parse_one_to_n(..., strip_position=True)` (`index.py`) wertet `Kategorie-ID:Position`, reine IDs und Mehrfachzuordnungen korrekt aus (`list_categories_tree`, `search_knowledge_items` und `list_uncategorized` stimmen überein); `INDEX_SCHEMA_VERSION = "2"` weist veraltete Schema-1-Indizes fail-closed mit `index-schema-mismatch` und deutschem Neuaufbau-Hinweis ab.
- **P2-4 (1:1-Feldliste mit `bruecke-10.1`):** `EDITABLE_FIELDS` (`write_proposals.py`) entspricht exakt den 16 Feldern aus `bridge/CitaviBridge.cs.in` (`Editable`, inkl. `AccessDate`, ohne die 18 abgelehnten Felder wie `Notes`); dynamisch gegen `bridge/CitaviBridge.cs.in` getestet.
- **P2-5 (`match_index=0` vs. fehlend):** `build_add_pdf_highlight_proposal` (`write_proposals.py`) und `prepare_add_pdf_highlight` (`server.py`) nutzen `match_index: int | None = None`, sodass `0` als `matchIndex="0"` serialisiert wird, `1` als `matchIndex="1"` und `None` ohne Attribut mehrdeutige Treffer weiterhin streng abweist.
- **P2-6 (WAL-Transaktion & Crash-Recovery im Setup):** `_transactional_setup` / `recover_transaction` (`setup.py`) und `_check_setup_transaction` (`host_adapter.py`) sichern alle Verbindungsdateien (inkl. spätem `Workspace/CLAUDE.md` und `activation.json`) sowie beide Python-Umgebungen über ein dauerhaftes `setup-transaction.json`-Journal (`setup.lock`). Späte Dateifehler rollen atomar zurück; nach einem harten Prozessabbruch blockieren Host & Bootstrap fail-closed (`interrupted-setup-transaction`) und `setup.py recover` / `update` stellt einen konsistenten Zustand mit 0 Rest-Backups wieder her (mit zwei Kits & echten Python-Interpretern getestet).
- **P3-1 & P3-2:** Einheitliche Unicode-Normalisierung (`_fts_normalize`) in FTS5 (`Straße`/`STRASSE`/`strasse` in Feldfilter **und** Volltextsuche identisch) sowie präzisierte Komplexitätsangabe $O(N + M + L)$ inkl. Worst-Case-Hinweis in `index.py`.
- **Verifikation (`mcp-0.3.0-rc7`):** **284 / 284 Python-Tests** (`0` Fehler, `0` übersprungen), **19 Desktop-Tests** (`18` bestanden, `1` begründeter Windows-Symlink-Skip, `0` Fehler), **4 / 4 Node-Launcher-Tests** (`0` Fehler) = **306 bestanden / 307 gesamt**, `tools/build.py --bridge-repo ../citavi-file-bridge` (`bruecke-10.1`, `0` Privatdaten-Treffer).

---

# Teststand MCP 0.3.0-rc6 (Schließung des RC5-Nachreview-P2-Befunds zur Mehrfach-ISBN-Zählung) – 3. Dezember 2026

Der einzige verbliebene P2-Befund aus dem Abschluss-Nachreview zu `mcp-0.3.0-rc5` (0 P1, 1 P2) ist geschlossen:
- **P2 (Exakter `candidate_count` bei Mehrfach-ISBN unabhängig vom `limit`):** `find_duplicates_in_index` (`index.py`) zählt gemeinsame ISBN-Paare über `_count_shared_isbn_pairs` mittels Signaturkompression (Einzel-ISBN vs. eindeutige Mehrfach-ISBN-`frozenset`-Signaturen) exakt ohne Paar-Materialisierung für alle 7 Inklusion-Exklusion-Terme ($|D|$, $|I|$, $|T|$, $|D \cap I|$, $|D \cap T|$, $|I \cap T|$, $|D \cap I \cap T|$). Damit ist `candidate_count` für jedes `limit` (`1..500`, gekürzt wie ungekürzt) exakt identisch und speicherbegrenzt.
- **Regressionstests (`tests/test_rc5_review_regressions.py`):** Gekürzte Mehrfach-ISBN-Abfragen (`limit=1..4` -> konstant `candidate_count=4`), sich überlappende Mehrfach-ISBN-/DOI-/Titel-Signaturen sowie 500-Titel-Mehrfach-ISBN-Bucket (`candidate_count=124.750` statt `249.500`).
- **Verifikation (`mcp-0.3.0-rc6`):** **278 / 278 Python-Tests** (`0` Fehler, `0` übersprungen), **19 Desktop-Tests** (`18` bestanden, `1` begründeter Windows-Symlink-Skip, `0` Fehler), **4 / 4 Node-Launcher-Tests** (`0` Fehler) = **300 bestanden / 301 gesamt**, `tools/build.py --bridge-repo ../citavi-file-bridge` (`bruecke-10.1`, `0` Privatdaten-Treffer).

---

# Teststand MCP 0.3.0-rc5 (Schließung aller 3 P2-Zusatzbefunde aus dem RC2/RC4-Review) – 3. Dezember 2026

Alle **3 zusätzlichen P2-Befunde** (ohne weitere P1-Blocker im geprüften Diff `mcp-0.2.0-rc2..mcp-0.3.0-rc2` / Stand RC4) sind geschlossen und durch `tests/test_rc5_review_regressions.py` abgesichert:
- **P2-1 (Unicode-/Umlaut-Suche in allen Offline-Index-Filtern):** `SnapshotIndex._connect()` (`index.py`) registriert deterministische SQLite-UDFs `py_casefold` und `py_contains` auf Basis von Unicode-NFC + `.casefold()` und ersetzt sämtliche ASCII-limitierten `lower(...) LIKE ?`-Filter in `search_references` (`author`, `reference_type`, `category`, `keyword`, `group`), `search_knowledge_items` (`category`, `quotation_type`) sowie `list_entities` (`query`). Umlaute (`Ä/ä`, `Ö/ö`, `Ü/ü`), Akzente, `ß`/`ss`, NFD/NFC-Varianten und literale `%`/`_`-Zeichen (kein `LIKE`-Wildcard-Leck) werden zuverlässig gefunden.
- **P2-2 (Einstufiges BibTeX-Escaping & unverfälschte DOI-/URL-Felder):** `_escape_bibtex` (`exporters.py`) maskiert alle LaTeX-/BibTeX-Sonderzeichen (`\`, `{`, `}`, `%`, `&`, `$`, `#`, `_`, `~`, `^`) in einem einzigen Durchlauf via `str.translate` ohne doppelte Maskierung generierter Klammern (`\textbackslash{}`, `\textasciitilde{}`, `\textasciicircum{}` statt `\textbackslash\{\}`). `doi`- und `url`-Felder werden über `_sanitize_bibtex_verbatim` ohne Zerstörung von `_`, `&`, `%`, `#` exportiert (nur rohe `{`/`}` werden für Klammerbalance als `%7B`/`%7D` neutralisiert).
- **P2-3 (Speicherbegrenzte $O(N + \text{limit})$-Dublettensuche):** `find_duplicates_in_index` (`index.py`) streamt die exakt besten `limit` Paare (Rangfolge `(-len(evidence), left_id, right_id)`) über gestaffelte Min-Heaps (3-, 2-, 1-Evidenz-Buckets) ohne jemals alle $\binom{K}{2}$ Paare großer Buckets zu materialisieren, und berechnet `candidate_count` exakt via Inklusion-Exklusion in $O(N)$ (`truncated`-Kennzeichnung inklusive; im 1.000-Titel-Gleichheitsbucket-Test mit 499.500 theoretischen Paaren unter `tracemalloc` verifiziert).
- **Verifikation (`mcp-0.3.0-rc5`):** **277 / 277 Python-Tests** (`0` Fehler, `0` übersprungen), **19 Desktop-Tests** (`18` bestanden, `1` begründeter Windows-Symlink-Skip, `0` Fehler), **4 / 4 Node-Launcher-Tests** (`0` Fehler) = **299 bestanden / 300 gesamt**, `tools/build.py --bridge-repo ../citavi-file-bridge` (`bruecke-10.1`, `0` Privatdaten-Treffer).

---

# Teststand MCP 0.3.0-rc4 (Schließung aller 2 P1- und 1 P2-Nachreview-Befunde aus `mcp-0.3.0-rc3`) – 3. Dezember 2026

Alle **3 verbleibenden Befunde** aus dem Nachreview zu `mcp-0.3.0-rc3` sind geschlossen und durch `tests/test_rc4_review_regressions.py` abgesichert:
- **P1-1 (`LocalTest` vollständig im MCP-Schreibpfad deaktiviert):** `ALLOWED_WRITE_MODES` (`write_transport.py`), `SUPPORTED_SETUP_WRITE_MODES` (`setup.py`), `machine_settings` (`host_adapter.py`) und `bootstrap.py` lassen ausschließlich die durch `bruecke-10.1` vollständig mit `CloudWriteSafety`/`planProtocolRequired` abgesicherten Modi `readonly`, `CloudTestWrites` und `CloudOriginalWrites` zu; `LocalTest` scheitert überall (inkl. Alt-`machine.json` und direktem `PlanWriteTransport`) vor jeder Publikation (`0` Aufträge). Für `CloudTestWrites` und `CloudOriginalWrites` ist der volle Pfad **Prepare → Apply → Save** in `test_rc3_review_regressions.py` getestet.
- **P1-2 (Korrekter Makro-Fenstertitel & konsistentes `adapter_read_only`):** `macro_addon.cs.in` erhält den von `CitaviBridge.cs.in` gesetzten Fenstertitel samt Modus (`CLOUD READONLY` / `CLOUD TEST` / `CLOUD ORIGINAL`) und Projektname (`VERBINDE - <baseTitle>`, `BEREIT - <baseTitle>` / `FEHLER - <baseTitle>`). `Tools` (`tools.py`) und `server.py` liefern in `bridge_status`, Offline-Abfragen, Schreibtools und Fehlerpfaden denselben `adapter_read_only`-Wert getrennt von `bridge_writes_enabled` (Checkbox); `setup.py` verwendet `citavi-readonly` für Read-Only- und `citavi-bridge` für geplante Schreibkonfigurationen.
- **P2-1 (Transaktionaler Rollback beider Python-Umgebungen bei fehlgeschlagenem `setup.update`):** `_transactional_env_sync` (`setup.py`) benennt bestehende `Python-Umgebung` und `Desktop-Python` vor `uv sync` atomar in `.rollback-<hex>` um und stellt bei jedem Fehler (z. B. gesperrter `Citavi-Verbinden.cs`) beide Umgebungen samt Konfigurationsdateien exakt auf das vorherige Kit zurück — im echten Zwei-Kit-Offline-Upgrade-Test (`test_p2_1_failed_update_rolls_back_both_python_environments_to_previous_kit`) in beiden Interpretern verifiziert.
- **Verifikation (`mcp-0.3.0-rc4`):** **273 / 273 Python-Tests** (`0` Fehler, `0` übersprungen), **19 Desktop-Tests** (`18` bestanden, `1` begründeter Windows-Symlink-Skip, `0` Fehler), **4 / 4 Node-Launcher-Tests** (`0` Fehler) = **295 bestanden / 296 gesamt**, `tools/build.py --bridge-repo ../citavi-file-bridge` (`bruecke-10.1`, `0` Privatdaten-Treffer).

---

# Teststand MCP 0.3.0-rc3 (Schließung aller 4 P1- und 2 P2-Review-Befunde aus `mcp-0.3.0-rc2`) – 3. Dezember 2026

Alle **6 Befunde** aus dem unabhängigen Code-Review zu `mcp-0.3.0-rc2` sind geschlossen und mit dedizierten Regressionstests in `tests/test_rc3_review_regressions.py` abgesichert:
- **P1-1 (Plan-Hash `.NET OuterXml`-kompatibel):** `dotnet_outer_xml_bytes` / `hash_dotnet_outer_xml` (`write_transport.py`) rekonstruieren exakt `.NET XmlDocument(PreserveWhitespace=true).DocumentElement.OuterXml` (inkl. literalem CR/LF/TAB in Textknoten, `&#xD;`/`&#xA;` in Attributen, `<tag />` vs. `<tag></tag>`, Umlauten und Leerraum) — gegen alle **7 realen `C5-101-rc13`-Pläne** 7/7 bitgleich verifiziert; die Transportdarstellung erhält `&#xD;` verlustfrei für `.NET LoadXml`.
- **P1-2 (Offline-Index-Projektbindung):** `SnapshotIndex` prüft `meta.connection_identifier` bei jeder Abfrage und jedem Export über dieselbe offene SQLite-Verbindung gegen `machine_project_matcher(machine)` (`host_adapter.py` → `server.py`); fremde und fehlende Projektkennungen scheitern fail-closed (`index-project-mismatch`, `data={}`).
- **P1-3 (Durchgängige Schreibmodi `readonly`, `CloudTestWrites`, `CloudOriginalWrites`, `LocalTest`):** `setup.py` (`--write-mode`, `--project-path`), `macro_source`, `bootstrap.py`, `host_adapter.py` und `PlanWriteTransport.check_manifest()` sind vollständig abgeglichen; `PlanWriteTransport` und `bootstrap.activate` prüfen `cloudMode` und `planProtocol="1"` im Manifest vor Veröffentlichung (`write-mode-manifest-mismatch`, `0` Aufträge).
- **P1-4 (Aktivierungssynchronisierte Veröffentlichung für Lesen und Schreiben):** `publish_new(..., publish_guard=...)` (`safety.py`, `client.py`, `write_transport.py`) schreibt und `fsync`t die unsichtbare `.tmp`-Datei außerhalb von `activation.lock`, erwirbt dann exklusiv `activation.lock` für die letzte Prüfung (`check_manifest` + `pre_publish_check`) und das atomare `rename`, und gibt `activation.lock` sofort vor dem Warten auf die Antwort wieder frei (`0` Aufträge an S1 bei gleichzeitigem S2-Commit).
- **P2-1 (Atomares `setup.py update` mit Rollback & Ablösung veralteter Aktivierungen):** `_write_connection_files` ersetzt Makro/Skripte zuerst und `machine.json` zuletzt mit vollständigem Rollback im Fehlerfall (gesperrte Makrodatei hinterlässt keine gemischten Kit-Versionen); `setup.update` archiviert und entfernt veraltete geschlossene `activation.json` aus älteren Kits unter `activation.lock`, sodass der nächste Aufruf sauber `no-active-bridge-session` mit deutschem `control.hint` liefert.
- **P2-2 (Sammelbandtitel im BibTeX-/CSL-JSON-Export):** `SnapshotIndex._fetch_export_rows` löst über dieselbe DB-Verbindung `parent_id`-Elternwerke auch beim Einzelexport eines `Contribution`-Datensatzes auf; `exporters.py` gibt `booktitle` (BibTeX) und `container-title` (CSL-JSON) samt Eltern-Herausgeber/Verlag/Ort aus.

---

# Teststand MCP 0.3.0-rc2 (Stufen 2b–2d + B1 typisierte `prepare_*`-Helfer + B2 BibTeX/CSL-JSON) – 3. Dezember 2026

Ergänzung gegenüber `mcp-0.3.0-rc1`:
- **B1 (`write_proposals.py`, `server.py`, `test_exporters_and_proposals.py`):** 11 typisierte, strikt validierende `prepare_*`-Komfort-Werkzeuge im doppelt gesicherten `write`-Toolset (`prepare_field_edit`, `prepare_create_knowledge_item`, `prepare_update_knowledge_item`, `prepare_add_pdf_highlight`, `prepare_assign_keywords`, `prepare_assign_groups`, `prepare_add_task`, `prepare_update_task`, `prepare_add_reference_link`, `prepare_set_citation_style`, `prepare_undo`). Erzeugen XML ausschließlich über `xml.etree.ElementTree`, leiten ausnahmslos an `PlanWriteTransport.prepare_write_plan` weiter, sind bei `write_mode="readonly"` nicht registriert und weisen ungültige Eingaben vor Veröffentlichung (`0` Aufträge) ab.
- **B2 (`exporters.py`, `index.py`, `server.py`, `test_exporters_and_proposals.py`):** Deterministischer Offline-Export als **BibTeX** (`export_bibtex`) und **CSL-JSON 1.0** (`export_csl_json`) im `search`-Toolset aus dem lokalen Snapshot-Index (`100 %` offline, LaTeX-Escaping, eindeutige Zitierschlüssel, optional nicht-überschreibende Dateiablage unter `Index/Exports/`).
- **Verifikation (`mcp-0.3.0-rc2`):** **264 Python-Tests** (`0` Fehler), **19 Desktop-Tests** (`18` bestanden, `1` Windows-Symlink-Skip), **4 Node-Launcher-Tests** (`0` Fehler), `tools/build.py --bridge-repo ../citavi-file-bridge` (`bruecke-10.1`, `0` Privatdaten-Treffer).

---

# Teststand MCP 0.3.0-rc1 (Stufen 2b + 2c + 2d auf Basis 0.2.0-rc2 / `bruecke-10.1`) – 3. Dezember 2026

Vollständiger Funktionsausbau **`0.3.0`** (gebunden an Git-Tag **`bruecke-10.1`**, Commit `e11a01525504617cccede686e9293fbd2073a514`, `implementationVersion="10.1-rc15"`, Python `==3.12.*` uv-verwaltet, MCP SDK `2.3.0`, keine weiteren Drittabhängigkeiten). Alle 263 Stufe-2a-Prüfungen bleiben unverändert grün (`CITAVI_MCP_TOOLSETS` ungesetzt → exakt die 5 Basis-Werkzeuge).

### Neue Stufen & Module in `0.3.0-rc1`

- **Stufe 2b-1 (`client.py`, `test_extended_client.py`):** 12 neue typisierte `bruecke-10.1`-Leseoperationen (`list-categories-tree`, `list-knowledge-items`, `list-organizer`, `list-project-entities`, `get-citation-style`, `find-citavi-duplicates`, `lookup-identifier`, `export-ris`, `list-attachments`, `export-attachment`, `pdf-extract-text`, `pdf-search-text`) mit strenger Eingabevalidierung, SHA-256-/Pfadprüfung und strikter Lesegrenze (`operation-not-readonly` für jeden Schreibbefehl auf `FileClient`).
- **Stufe 2b-2 (`index.py`, `test_index.py`):** Atomarer lokaler SQLite-FTS5- + TF-IDF-/Zeichen-4-Gramm-Semantik-Index (`citavi-index.sqlite3`), reine Python-3.12-Stdlib, Injektionsschutz im FTS5-Parser, strikte `mode=ro`-Leseverbindungen mit sofortigem Handle-Close, ehrliche Frische-Metadaten unter `control` (`readScope="local-sqlite-index"`, `data_freshness="snapshot-index-not-live"`, `index_snapshot_sha256`, `index_age_seconds`).
- **Stufe 2b-3 (`toolsets.py`, `citability.py`, `tools.py`, `server.py`, `host_adapter.py`, `desktop/launch.cjs`, `test_toolsets_2b.py`):** Modulares `CITAVI_MCP_TOOLSETS` (`core`, `search`, `knowledge`, `analysis`, `pdf`, `semantic`, `write`, `all-readonly`), lokale Zitierbarkeits-Heuristik (`citability.py`, inspiriert durch `ClaudeCitavi v0.4.1`, MIT, siehe `NOTICE.md`), 100 % offline-fähige Index- & Audit-Abfragen selbst bei geschlossenem Citavi-Makro.
- **Stufe 2c (`server.py`, `test_pdf_and_semantic.py`):** `pdf`-Toolset (`list_attachments`, `export_attachment` inkl. `CacheAsync`, `pdf_extract_text` inkl. römischer `PageLabels` und 25-Seiten-Limit, `pdf_search_text` inkl. Quads) sowie `semantic`-Toolset (`semantic_search` 100 % offline).
- **Stufe 2d (`write_transport.py`, `server.py`, `host_adapter.py`, `test_write_transport.py`):** Doppelt gesicherter 2-Schritt-Schreibtransport (`PlanWriteTransport`) – `prepare_write_plan`, `apply_write_plan`, `save_project`, `rebaseline_write_state`. Schreibwerkzeuge werden **ausschließlich** registriert, wenn **sowohl** `write` in `CITAVI_MCP_TOOLSETS` **als auch** ein freigegebener `write_mode` (`CloudTestWrites`, `CloudOriginalWrites`, `LocalTest` mit `read_only=false`) in `machine.json` konfiguriert ist. Keine Löschbefehle, SHA-256-Prüfung des unveränderlichen `<writePlan>`-Elements, `<24h`-Archivbeleg-Prüfung im Cloud-Modus, keine automatischen Retries, `remoteVerified=false`.

### Gesamtergebnis Offline-Verifikation (`0.3.0-rc1`)

- **Python (`tests/`):** **260 / 260 bestanden** (`0` Fehler, `0` übersprungen im kombinierten Lauf inkl. `uvx`, `UV_OFFLINE=1` entpackte `.mcpb`, AP-11..AP-20, 2.000-Titel-Lasttest in 1,809 s / max. 30.796 B/Seite, alle 2b–2d-Tests).
- **Desktop (`desktop/`):** **19 Tests** (`18` bestanden, `1` begründeter Windows-Symlink-Skip, `0` Fehler).
- **Node-Launcher (`desktop/test_launch.cjs`):** **4 / 4 bestanden** (`0` Fehler).
- **Build & Privacy-Scan (`tools/build.py --bridge-repo ../citavi-file-bridge`):** `bruecke-10.1` (`e11a015`, `10.1-rc15`), `0` Privatdaten-Treffer.

---

# Teststand MCP 0.2.0-rc2 (Stufe 2a: AP-11 bis AP-20 + RC1-Nachreview-Abschluss) – 3. Dezember 2026

Basis-Fundament `0.2.0` (gebunden an Git-Tag **`bruecke-10.1`**, Commit `e11a01525504617cccede686e9293fbd2073a514`, `implementationVersion="10.1-rc15"`, Python `==3.12.*` uv-verwaltet, MCP SDK `2.3.0`). Sämtliche Befunde aus dem unabhängigen Code-Review zu `mcp-0.2.0-rc1` (**3 P1**, **4 P2**) sind geschlossen und durch Regressionstests abgesichert:

- **P1-1 (Strikte Endzustands- & Identitätsprüfung vor Sitzungswechsel):** `_read_manifest_state` (`host_adapter.py`) behandelt fehlende/unlesbare Manifeste sowie jede Identitätsabweichung gegen die gebundene `Config` (inkl. `processId`, `projectKey`, `session`, `startedUtc`) fail-closed als `unknown`; `process_check.session_state` wertet ausschließlich `state == "closed"` als `closed` und jeden unerwarteten Zustand als `unknown`. Alle drei Fälle blockieren einen Wechsel (`other-session-active`, `0` veröffentlichte Aufträge).
- **P1-2 (Vollständige Aktivierungsprüfung nach Erstbindung):** `SessionManager._verify_bound_activation` prüft `activation.json`, `binding.json` (Hash + Inhalt) und `READY.json` gegen `machine.json` frisch bei jedem Aufruf (entfernte `READY.json` oder veränderte `binding.json` scheitern mit `0` veröffentlichten Aufträgen).
- **P1-3 (Re-Prüfung unter erworbener `client.lock` vor Publikation):** `FileClient` führt `pre_publish_check()` nach Erwerb von `client.lock` und vor `publish_new` aus; wechselt die Aktivierung während der Sperrwartezeit, bricht der Auftrag vor Veröffentlichung ab (`other-session-active`, `0` Aufträge an alte oder neue Sitzung).
- **P2-1..P2-4:** Fehlende `READY.json`/`binding.json` und unerwartete Provider-Fehler liefern strukturierte `rejected-before-publication`-Antworten inkl. `control.session` (ebenso ungültige Werkzeugargumente); `setup.py update`/`initialize` synchronisieren Umgebungen vor dem Schreiben von `machine.json`/Makro (konsistenter Fehler-/Wiederanlaufpfad); `setup.py` und `desktop/launch.cjs` erzwingen `--python 3.12 --python-preference only-managed`; `README.md`, `PORTABLE.md`, `TESTSTAND.md` und `Nachweise/ZIEL-2.md` auf Stand `0.2.0` / `bruecke-10.1` aktualisiert.

### AP-11 bis AP-20 Übersicht

- **AP-11 (`tools/build.py` & Tag-Bindung):** Deterministisches Bauskript regeneriert `manifest.json`, `provider-files.json`, `kit-files.json`, verifiziert `bridge/CitaviBridge.cs.in` bitgleich gegen `bruecke-10.1` (`docs/BRIDGE-HERKUNFT.json`), scannt Privatdaten (`0` Treffer) und erzeugt bitgleiche `.mcpb`-Pakete.
- **AP-12 (Python `3.12` uv-verwaltet & `0.2.0`):** `requires-python = "==3.12.*"`, `uv.lock` aktualisiert, `--python-preference only-managed` in `setup.py` und `desktop/launch.cjs`, `pyvenv.cfg`-Wächter lehnt `codex-runtimes` und Nicht-3.12 ab.
- **AP-13 (`process_check.py`):** OS-Prozess- und PID-Reuse-Prüfung (`session_state` → `open | closed | dead | unknown`) via `OpenProcess`, `GetExitCodeProcess` und `GetProcessTimes` (`ctypes`); `unknown` fail-closed wie `open`.
- **AP-14 (Parallele Aufrufe):** In-Process-Serialisierung via `threading.Lock` in `server.py` + begrenztes Vorab-Warten (bis 10 s) auf `client.lock` vor Veröffentlichung (`10×` paralleles `get_field` → `10× success` mit eindeutigen Request-IDs; beide Windows-PowerShell-Lock-Interop-Tests grün).
- **AP-15 & AP-16 (Start ohne Sitzung & automatische Sitzungsübernahme):** Server startet immer, liefert alle 5 Werkzeuge und bei fehlender/toter Sitzung `no-active-bridge-session` samt deutschem `control.hint`; Audit unter `Logs/Clients/<uuid>/audit.ndjson`. `SessionManager` übernimmt neue Sitzungen desselben Projekts atomar ausschließlich nach nachweislichem `closed`/`dead`, niemals bei `open`/`unknown` (`other-session-active`) und niemals projektübergreifend; einmaliges `session_changed: true` + `previous_session`.
- **AP-17, AP-18, AP-19 (Hinweise, `setup.py update`, Launcher):** Feste deutsche `control.hint`-Texte für alle 6 Fehlercodes (streng frei von fremden Daten), atomares `setup.py update` mit AP-13-Live-Prüfung, optionaler `uv_path` mit `PATH`-Fallback in `desktop/launch.cjs`, `UV_OFFLINE=1`-Erststart aus frisch entpackter `.mcpb` und sitzungsfreies `start_code` mit Beleg unter `Logs/`.
- **AP-20 (Szenarien A–E, Parallel, Absturz & 2.000-Titel-Lasttest):** 2.000 Titel in 10 Seiten à 200 über realen MCP-Client in **~1,2 s**, maximale Seitengröße **30.458 Bytes**.

---

# Teststand MCP 0.1.1 – 7. November 2026

**165 Testmethoden bestanden**, jeweils im ASCII- und Umlautpfad mit getrennten installierten Umgebungen, ohne übersprungene Tests. Davon 74 Client-/Werkzeug-/CLI-/MCP-/Interopmethoden und 91 übernommene Analyse-/Word-Regressionen. Wiederholungen und dieselben 91 Tests in der Brückensuite werden nicht als zusätzliche neue Fälle addiert.

| Datei | Methoden |
| --- | ---: |
| test_client.py | 37 |
| test_dotnet_interop.py | 3 |
| test_review_regressions.py | 17 |
| test_server.py | 6 |
| test_tools.py | 11 |
| test_vendor_duplicates.py | 30 |
| test_vendor_word_chapters.py | 61 |

Umgebung: Windows, Python 3.12.14, MCP SDK 2.3.0, Windows PowerShell 5.1. Claudes unabhängiger 0.1.0-Lauf mit Python 3.12.15 bestand ebenfalls; 3.12.14 ist keine technische Voraussetzung. Paket benötigt Python ≥3.11. `uv.lock` pinnt Abhängigkeiten; uvx verwendet dieses Lockfile nicht automatisch.

Neu gegenüber 0.1.0: echte skalare .NET-Fehlerkinder, korrupte/abgeschnittene/unsupported Word-Streams, Vorabprüfung aller gelesenen XML-Teile, strukturierte Ausnahmen samt Kontext nach Snapshot, UV-Source-Cache-Invalidierung und Prüfung importierter Moduldateihashes, kodierte Listentitel, MAX_PATH-Vorprüfung und Publikationsstatus, Sharing-Violation samt Positivkontrollen, unbekannte Argumente, konsistente XML-Deklarationen und persistierte Planprovenienz ohne vollständige Tempkopien.

Drei SDK-freie .NET-Interopmethoden prüfen das echte XmlWriter-/Claim-/Antwortformat. Die Brücke v9.3 wird separat mit der wirklichen Dispatcherfunktion an flüchtigen isolierten SDK-Projekten geprüft: 390 C#/PowerShell-Assertions plus 91 Pythonmethoden je Pfad. Beide Aussagen sind ausdrücklich keine Live-Prüfung an einem Citavi-Projekt.

## Reproduktion

Kurze absolute bestehende Tempwurzel wählen: Die resultierende Fixture-`bridge`-Wurzel darf maximal 130 UTF-16-Codeeinheiten haben; tiefe Tempwurzeln scheitern bewusst vor Auftragspublikation. In der verwalteten Umgebung wurden Temp/Cache/Umgebungen explizit außerhalb des Quellbaums gesetzt.

```powershell
uv sync --locked
uv run --locked python -B -m unittest discover -s tests -v
```

Für den vollständigen Lauf mit zwei optionalen uvx-Tests: `uvx` im PATH, isoliertes `UV_TOOL_DIR` und `UV_CACHE_DIR` setzen, Abhängigkeiten und Hatchling einmal durch `uv sync --locked` sowie einen uvx-Hilfeaufruf online vorbereiten. Die Tests selbst verwenden `--offline`. Ohne diese Vorbereitung werden die beiden optionalen Cache-/uvx-Methoden übersprungen; das muss beim Berichten genannt werden. Auf Nicht-Windows-Systemen werden Windows-spezifische Interopmethoden zusätzlich übersprungen.

Die beiden echten stdio-/uvx-Rundreisen führen alle fünf Werkzeuge aus. Version und Hashes der importierten Moduldateien werden mit dem Quellbaum verglichen; damit reicht kein nur nominell gleiches Paket aus einem Altcache. Eine Scratch-Regression verändert ausschließlich die CLI-Python-Datei und verlangt trotz unveränderter pyproject-mtime den neuen geladenen Hash. Der eigentliche Hoststart ist auf `uv run --locked` umgestellt.

## Nachweise und Grenzen

Claudes unveränderte Repros wurden vor/nach den Änderungen wiederholt. Im alten Cachefall blieb der Hilfetext trotz Quelländerung gleich; im neuen Regressionstest wird der geänderte Modulhash beobachtet. Die drei unkontrollierten Archiv-/Kompressionsausnahmen verschwinden. Echte Fehlertexte erreichen `data`; kodierte Listentitel stoppen den .NET-Gegenpart nicht mehr. Einzelheiten und Reproduktionsgrenzen, insbesondere nicht erneut belegte Junction-Unterfälle, stehen in NACHARBEIT-CLAUDE-011.md.

Die Vendor-Planerlogik stammt weiterhin aus v9.2; zusätzlich zum Paketimport hat der Pfadeinstieg nun einen identischen Bytes-Einstieg als Delegationsziel. Alle 91 übernommenen Regressionen laufen gegen diese paketierten Module. Herkunft und Hashes stehen in VENDOR-HERKUNFT.json.

Noch kein Live-Test mit neuer Brücke/MCP, keine tatsächliche Hostaktivierung und kein Originalzugriff. SDK-/Word-Cloudformate, reale Exportlaufzeiten, unabhängige Serverrücklese und Wiederherstellung bleiben offen. Keine eigene Lizenz festgelegt, nichts veröffentlicht.
Zusätzliche Paketprüfungen: Wheel in einer frischen Umgebung installiert, dort alle sechs MCP-Integrationstestmethoden nochmals bestanden. Der empfohlene gelockte uv-stdio-Start führte separat alle fünf Werkzeuge gegen den Simulator aus und lieferte identische Moduldateihashes. Wiederholungen erhöhen die Zahl unterschiedlicher Testmethoden nicht.
