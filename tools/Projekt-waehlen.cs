// Citavi Bridge · MIT · Copyright (c) 2026 citavi-bridge-mcp contributors
// Einmal in Citavi ausführen. Keine Titeldaten, keine Anmeldung, keine Schreibfreigabe.
using System;
using System.IO;
using System.Xml;
using System.Drawing;
using System.Windows.Forms;
using SwissAcademic.Citavi;
using SwissAcademic.Citavi.Shell;

public static class CitaviMacro
{
    public static void Main()
    {
        try
        {
            var shell = Program.ActiveProjectShell;
            var p = shell == null ? null : shell.Project;
            if (p == null || p.IsDisposed) throw new InvalidOperationException("Öffne zuerst das gewünschte Projekt in Citavi.");
            bool local = p.ProjectType == ProjectType.DesktopSQLite;
            if (!local && p.ProjectType != ProjectType.DesktopCloud)
                throw new InvalidOperationException("Nur lokale Projekte und Citavi-Cloud-Projekte werden unterstützt.");
            var c = p.DesktopProjectConfiguration;
            string target = local ? c.SQLiteProjectInfo.FilePath : c.CloudProjectInfo.ConnectionIdentifier;
            if (String.IsNullOrWhiteSpace(target) || (!local && target != c.ConnectionIdentifier))
                throw new InvalidOperationException("Die Projektkennung ist nicht eindeutig.");
            string name = p.Name;
            string home = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            if (!Path.IsPathRooted(home)) throw new InvalidOperationException("Kein lokaler Benutzerordner verfügbar.");
            string folder = Path.Combine(home, "CitaviBridge", "Connections", Guid.NewGuid().ToString("N").Substring(0, 10));
            string bin = Path.GetDirectoryName(typeof(Program).Assembly.Location);
            using (var form = new Form())
            using (var font = new Font("Segoe UI", 10))
            using (var heading = new Font("Segoe UI", 16, FontStyle.Bold))
            {
                form.Text = "Citavi Bridge  ·  Einrichtung";
                form.Font = font;
                form.AutoScaleMode = AutoScaleMode.Font;
                form.AutoScroll = true;
                form.StartPosition = FormStartPosition.CenterScreen;
                form.ClientSize = new Size(594, 443);
                form.MinimumSize = new Size(450, 380);
                var layout = new TableLayoutPanel { Dock = DockStyle.Fill, Padding = new Padding(20), AutoScroll = true, ColumnCount = 1 };
                layout.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
                form.Controls.Add(layout);
                layout.Controls.Add(new Label { Text = "Dieses Projekt verbinden?", Font = heading, AutoSize = true });
                layout.Controls.Add(new Label { Text = local ? "Lokal auf diesem PC  ·  Nur lesen" : "Citavi Cloud  ·  Nur lesen", AutoSize = true });
                layout.Controls.Add(new TextBox { ReadOnly = true, Dock = DockStyle.Top, Text = name });
                layout.Controls.Add(new Label { Text = "Citavi-Programmordner", AutoSize = true, Margin = new Padding(3,12,3,2) });
                layout.Controls.Add(new TextBox { ReadOnly = true, Dock = DockStyle.Top, Text = bin });
                layout.Controls.Add(new Label { Text = "Neuer privater Verbindungsordner", AutoSize = true, Margin = new Padding(3,12,3,2) });
                var pathBox = new TextBox { ReadOnly = true, Dock = DockStyle.Top, Text = folder };
                layout.Controls.Add(pathBox);
                var note = new Label { AutoSize = true, MaximumSize = new Size(520,0), Margin = new Padding(3,12,3,8),
                    Text = "Speichert nur Projektname, Projektart und " + (local ? "Dateipfad" : "Cloud-Kennung") +
                        " in diesem Ordner. PDFs und Änderungen bleiben gesperrt. Hast du schon eine Verbindung? Dann schliesse dieses Fenster und nutze deine Startdatei." };
                layout.Controls.Add(note);
                var go = new Button { AutoSize = true, Padding = new Padding(12,5,12,5), Text = "Projektauswahl speichern" };
                layout.Controls.Add(go);
                go.Click += delegate {
                    try {
                        if (go.Tag != null) { Clipboard.SetText(folder); go.Text = "Pfad kopiert"; return; }
                        if (p.IsDisposed || Program.ActiveProjectShell != shell || !Object.ReferenceEquals(shell.Project,p) || p.Name != name ||
                            (local ? p.DesktopProjectConfiguration.SQLiteProjectInfo.FilePath : p.DesktopProjectConfiguration.CloudProjectInfo.ConnectionIdentifier) != target)
                            throw new InvalidOperationException("Das Projekt hat gewechselt. Bitte erneut starten.");
                        SaveSelection(folder, name, local, target);
                        go.Tag = true;
                        go.Text = "Ordnerpfad kopieren";
                        note.Text = "Gespeichert. Kopiere den Ordnerpfad für die KI oder Claude Desktop. Die Datei Citavi-Projekt.xml bleibt auf deinem PC. Anschliessend kannst du dieses Fenster schliessen.";
                        pathBox.SelectAll();
                    } catch (Exception ex) { MessageBox.Show(form, ex.Message, "Einrichtung"); }
                };
                form.ShowDialog();
            }
        }
        catch (Exception ex) { MessageBox.Show(ex.Message, "Citavi Bridge"); }
    }

    internal static void SaveSelection(string folder, string name, bool local, string target)
    {
        folder = Path.GetFullPath(folder);
        if (!Path.IsPathRooted(folder) || folder.StartsWith("\\") || Directory.Exists(folder) ||
            (folder + "\\bridge-data").Length > 130 || new DriveInfo(Path.GetPathRoot(folder)).DriveType != DriveType.Fixed)
            throw new IOException("Bitte einen neuen, kurzen, lokalen Verbindungsordner verwenden.");
        for (string d = folder; d != null; d = Path.GetDirectoryName(d))
            if (Directory.Exists(d) && (File.GetAttributes(d) & FileAttributes.ReparsePoint) != 0)
                throw new IOException("Keine umgeleiteten Ordner verwenden.");
        var doc = new XmlDocument();
        var root = doc.CreateElement("citaviSelection");
        doc.AppendChild(root);
        root.SetAttribute("name", name);
        root.SetAttribute("type", local ? "DesktopSQLite" : "DesktopCloud");
        root.SetAttribute("target", target);
        Directory.CreateDirectory(folder);
        using (var file = new FileStream(Path.Combine(folder, "Citavi-Projekt.xml"), FileMode.CreateNew, FileAccess.Write, FileShare.None))
            doc.Save(file);
    }
}
