# Lizenz und Herkunft

Citavi Bridge MCP steht unter der [MIT-Lizenz](LICENSE). Copyright (c) 2026 citavi-bridge-mcp contributors. Die Lizenz gilt für die eigenen Quellen, die Dokumentation, die Startprogramme sowie die eigenen Bestandteile der generierten Pakete.

## Eingebettete Citavi-Dateibrücke

Die C#-Quellen in `bridge/CitaviBridge.cs.in` stammen aus [citavi-file-bridge](https://github.com/citavi-mcp/citavi-file-bridge). [BRIDGE-HERKUNFT.json](docs/BRIDGE-HERKUNFT.json) dokumentiert Version, Commit und Hashes. Die Analysewerkzeuge und ihre Tests gehen auf dieselbe Dateibrücke zurück. Ihre Herkunft ist in [VENDOR-HERKUNFT.json](docs/VENDOR-HERKUNFT.json) dokumentiert.

```text
MIT License

Copyright (c) 2026 citavi-file-bridge contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## ClaudeCitavi von Dennis Hertell

Vielen Dank an **Dennis Hertell** für [ClaudeCitavi v0.4.1](https://github.com/DennisHertell/ClaudeCitavi/tree/v0.4.1) und die Freigabe unter der [MIT-Lizenz](https://github.com/DennisHertell/ClaudeCitavi/blob/v0.4.1/LICENSE). Teile der SDK-Inspektion, der PDF-Textsuche und Textextraktion mit PDFTron, der Markierungen, der Anhangsverwaltung, der Zitationsstile und der Wissensorganisation in `ReadAndInspect.cs`, `KnowledgeAndPdfEdits.cs` und `OrganizeAndStyleEdits.cs` wurden übernommen oder für das Datei- und Planprotokoll angepasst. Die Zitierbarkeitsheuristik in `citability.py` und die Gestaltung mehrerer Werkzeuge wurden durch ClaudeCitavi angeregt. Der folgende Hinweis ist bei der Weitergabe beizubehalten.

```text
MIT License

Copyright (c) 2026 Dennis Hertell

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Weitere Projekte und Bestandteile

Die Einteilung in Werkzeuggruppen orientiert sich auch an [zotero-mcp](https://github.com/54yyyu/zotero-mcp). Das Python-SDK [MCP](https://github.com/modelcontextprotocol/python-sdk) und seine Abhängigkeiten werden über `uv.lock` separat installiert und behalten ihre eigenen Lizenzen. Citavi und insbesondere die SDK- und PDFNet-Bibliotheken gehören zur separat installierten Citavi-Software. Sie werden nicht mit den Paketen ausgeliefert. Citavi Bridge ist ein unabhängiges Projekt.
