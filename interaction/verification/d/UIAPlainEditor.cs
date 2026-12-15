// Independent external UIA compatibility fixture, not a game or chat sender.
// The native, single-line WinForms EDIT exposes a writable UIA Value pattern.
// This is a positive compatibility sample; it does not imply Notepad support.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Web.Script.Serialization;
using System.Windows.Forms;

internal static class UIAPlainEditor
{
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern IntPtr LoadKeyboardLayout(string layout, uint flags);
    [DllImport("user32.dll")]
    private static extern IntPtr ActivateKeyboardLayout(IntPtr layout, uint flags);

    [STAThread]
    private static void Main()
    {
        // Change this fixture's GUI thread, not persistent Windows settings.
        // Do not commit or cancel an IME composition or simulate Enter.
        IntPtr english = LoadKeyboardLayout("00000409", 0);
        if (english != IntPtr.Zero)
            ActivateKeyboardLayout(english, 0);
        try
        {
            InputLanguage available = InputLanguage.FromCulture(new CultureInfo("en-US"));
            if (available != null)
                InputLanguage.CurrentInputLanguage = available;
        }
        catch (ArgumentException) { }
        catch (InvalidOperationException) { }

        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Application.Run(new EditorForm());
    }

    private sealed class EditorForm : Form
    {
        [DllImport("kernel32.dll")]
        private static extern uint GetCurrentThreadId();
        [DllImport("user32.dll")]
        private static extern IntPtr GetKeyboardLayout(uint thread);
        [DllImport("user32.dll")]
        private static extern IntPtr GetForegroundWindow();
        [DllImport("imm32.dll")]
        private static extern IntPtr ImmGetContext(IntPtr window);
        [DllImport("imm32.dll")]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool ImmIsIME(IntPtr layout);
        [DllImport("imm32.dll")]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool ImmReleaseContext(IntPtr window, IntPtr context);
        [DllImport("imm32.dll", CharSet = CharSet.Unicode)]
        private static extern int ImmGetCompositionStringW(IntPtr context, uint index,
                                                          IntPtr buffer, uint length);

        private readonly TextBox draft = new TextBox();
        private readonly Label status = new Label();
        private readonly Label logStatus = new Label();
        private readonly Timer observer = new Timer();
        private readonly JavaScriptSerializer serializer = new JavaScriptSerializer();
        private readonly string logPath = Path.Combine(AppDomain.CurrentDomain.BaseDirectory,
                                                       "editor-observations.jsonl");
        private readonly UTF8Encoding utf8 = new UTF8Encoding(false);
        private string lastSnapshot = null;
        private int enterCount;
        private long sequence;

        internal EditorForm()
        {
            Text = "D UIA Plain Editor - external compatibility fixture";
            AccessibleName = "D external editor window";
            StartPosition = FormStartPosition.Manual;
            Location = new Point(850, 160);
            ClientSize = new Size(650, 220);
            MinimumSize = new Size(500, 250);
            Font = new Font("Segoe UI", 11F);
            ImeMode = ImeMode.NoControl;

            Label instructions = new Label();
            instructions.Text = "Independent single-line editor for UI Automation tests.\r\n" +
                                "No network, save, or send action. Enter only increments a local counter.";
            instructions.Location = new Point(16, 14);
            instructions.Size = new Size(620, 54);
            instructions.Anchor = AnchorStyles.Top | AnchorStyles.Left | AnchorStyles.Right;
            Controls.Add(instructions);

            draft.Location = new Point(16, 78);
            draft.Width = 618;
            draft.Anchor = AnchorStyles.Top | AnchorStyles.Left | AnchorStyles.Right;
            draft.Multiline = false;
            draft.AcceptsReturn = false;
            draft.MaxLength = 0;
            draft.ReadOnly = false;
            draft.ImeMode = ImeMode.NoControl;
            draft.AccessibleName = "D external draft";
            draft.AccessibleDescription = "Sample draft; UIA Value pattern positive fixture; no send action";
            draft.Text = "D_UIA_ORIGINAL";
            draft.TextChanged += delegate { Observe("text_changed"); };
            draft.GotFocus += delegate { Observe("focus_gained"); };
            draft.LostFocus += delegate { Observe("focus_lost"); };
            draft.KeyDown += OnDraftKeyDown;
            Controls.Add(draft);

            status.Location = new Point(16, 122);
            status.Size = new Size(618, 42);
            status.Anchor = AnchorStyles.Top | AnchorStyles.Left | AnchorStyles.Right;
            status.AccessibleName = "D local Enter and layout status";
            Controls.Add(status);

            logStatus.Location = new Point(16, 173);
            logStatus.Size = new Size(618, 40);
            logStatus.Anchor = AnchorStyles.Top | AnchorStyles.Left | AnchorStyles.Right;
            logStatus.AutoEllipsis = true;
            logStatus.Text = "Local observations: " + logPath;
            Controls.Add(logStatus);

            observer.Interval = 100;
            observer.Tick += delegate { Observe("poll"); };
            InputLanguageChanged += delegate { Observe("layout_changed"); };
            Activated += delegate { Observe("activated"); };
            Deactivate += delegate { Observe("deactivated"); };
            Shown += delegate
            {
                draft.Focus();
                Observe("shown");
                observer.Start();
            };
            FormClosing += delegate
            {
                observer.Stop();
                Observe("closing");
            };
            FormClosed += delegate { observer.Dispose(); };
        }

        private int? CompositionLength()
        {
            if (!draft.IsHandleCreated)
                return null;
            IntPtr context = ImmGetContext(draft.Handle);
            if (context == IntPtr.Zero)
                return null;
            try
            {
                int bytes = ImmGetCompositionStringW(context, 8, IntPtr.Zero, 0);
                return bytes < 0 ? (int?)null : bytes;
            }
            finally { ImmReleaseContext(draft.Handle, context); }
        }

        private void OnDraftKeyDown(object sender, KeyEventArgs args)
        {
            if (args.KeyCode != Keys.Enter)
                return;
            // This fixture never asks an IME to finish composition. Unknown or
            // active composition is left to the user's normal IME processing.
            int? composition = CompositionLength();
            if (!composition.HasValue || composition.Value != 0)
                return;
            enterCount++;
            args.Handled = true;
            args.SuppressKeyPress = true;
            Observe("manual_enter");
        }

        private static string Sha256(string value)
        {
            using (SHA256 hash = SHA256.Create())
            {
                byte[] bytes = hash.ComputeHash(Encoding.UTF8.GetBytes(value));
                StringBuilder output = new StringBuilder(bytes.Length * 2);
                foreach (byte item in bytes)
                    output.Append(item.ToString("x2", CultureInfo.InvariantCulture));
                return output.ToString();
            }
        }

        private void Observe(string reason)
        {
            if (IsDisposed || !IsHandleCreated || !draft.IsHandleCreated)
                return;
            string language;
            try { language = InputLanguage.CurrentInputLanguage.Culture.Name; }
            catch (Exception) { language = "unknown"; }
            uint thread = GetCurrentThreadId();
            long layout = GetKeyboardLayout(thread).ToInt64();
            int? composition = CompositionLength();
            status.Text = String.Format(CultureInfo.InvariantCulture,
                "Enter count: {0}    Layout: {1} (0x{2:x})\r\nIMM composition bytes: {3}",
                enterCount, language, layout,
                composition.HasValue ? composition.Value.ToString(CultureInfo.InvariantCulture) : "unknown");
            Dictionary<string, object> snapshot = new Dictionary<string, object>();
            snapshot["text"] = draft.Text;
            snapshot["text_sha256"] = Sha256(draft.Text);
            snapshot["enter_count"] = enterCount;
            snapshot["window_hwnd"] = Handle.ToInt64();
            snapshot["input_hwnd"] = draft.Handle.ToInt64();
            snapshot["foreground_hwnd"] = GetForegroundWindow().ToInt64();
            snapshot["input_focused"] = draft.Focused;
            snapshot["layout"] = language;
            snapshot["layout_hkl"] = layout;
            snapshot["imm_is_ime"] = ImmIsIME(new IntPtr(layout));
            snapshot["composition_bytes"] = composition;
            snapshot["process_id"] = Process.GetCurrentProcess().Id;
            snapshot["thread_id"] = thread;
            snapshot["process_path"] = Application.ExecutablePath;
            string signature = serializer.Serialize(snapshot);
            if (signature == lastSnapshot)
                return;
            Dictionary<string, object> record = new Dictionary<string, object>();
            record["observation_version"] = 1;
            record["sequence"] = sequence + 1;
            record["created_at"] = DateTimeOffset.UtcNow.ToString("o", CultureInfo.InvariantCulture);
            record["reason"] = reason;
            record["snapshot"] = snapshot;
            try
            {
                File.AppendAllText(logPath, serializer.Serialize(record) + "\n", utf8);
                sequence++;
                lastSnapshot = signature;
                logStatus.Text = "Local observations: " + logPath;
            }
            catch (Exception failure)
            {
                // An observation failure must not cause an editor write or a
                // false assertion that an input operation was sent.
                logStatus.Text = "Observation log unavailable: " + failure.Message;
            }
        }
    }
}
