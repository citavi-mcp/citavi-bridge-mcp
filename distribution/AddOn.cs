using System;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Windows.Forms;
using SwissAcademic.Citavi.Shell;
using SwissAcademic.Controls;

[assembly: AssemblyTitle("Citavi Bridge")]
[assembly: AssemblyVersion("1.3.1.0")]
[assembly: AssemblyFileVersion("1.3.1.0")]
[assembly: System.Runtime.InteropServices.Guid("216b359c-d00b-44d8-8fc3-f17cff630381")]

namespace CitaviBridge
{
    public sealed class AddOn : CitaviAddOn<MainForm>
    {
        private const string Command = "CitaviBridge.Connect.216b359c";
        private static readonly ConditionalWeakTable<MainForm, object> Registered =
            new ConditionalWeakTable<MainForm, object>();

        public AddOn()
        {
            Id = new Guid("216b359c-d00b-44d8-8fc3-f17cff630381");
            Name = "Citavi Bridge";
            Version = typeof(AddOn).Assembly.GetName().Version;
        }

        public override void OnHostingFormLoaded(MainForm form)
        {
            if (form == null || form.IsDisposed) return;
            try
            {
                // Citavi may notify us twice for one window. Do not retain closed forms.
                Registered.GetValue(form, Register);
            }
            catch (Exception ex)
            {
                MessageBox.Show(form, "Der Menüeintrag konnte nicht angelegt werden.\n" + ex.Message,
                    "Citavi Bridge", MessageBoxButtons.OK, MessageBoxIcon.Warning);
            }
        }

        private static object Register(MainForm form)
        {
            var tools = form.GetMainCommandbarManager()
                .GetReferenceEditorCommandbar(MainFormReferenceEditorCommandbarId.Menu)
                .GetCommandbarMenu(MainFormReferenceEditorCommandbarMenuId.Tools);
            if (tools == null) throw new InvalidOperationException("Menü Extras fehlt.");
            var button = tools.AddCommandbarButton(Command, "Citavi Bridge verbinden…",
                CommandbarItemStyle.Text, null);
            if (button == null) throw new InvalidOperationException("Schaltfläche fehlt.");
            button.HasSeparator = true;
            return new object();
        }

        public override void OnBeforePerformingCommand(MainForm form, BeforePerformingCommandEventArgs e)
        {
            if (e == null || e.Handled || e.Key != Command) return;
            e.Handled = true;
            if (form == null || form.IsDisposed || (e.Form != null && !Object.ReferenceEquals(form, e.Form))) return;
            CitaviMacro.Connect(form);
        }
    }
}
