// Compile as a 64-bit .NET Framework Windows application. This control has
// no send action, clipboard integration, persistence, or global input hooks.
using System;
using System.Drawing;
using System.IO;
using System.Runtime.InteropServices;
using System.Windows.Forms;

[ComImport, Guid("71C6E74C-0F28-11D8-A82A-00065B84435C"),
 InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface ITfInputProcessorProfileMgr
{
    [PreserveSig]
    int ActivateProfile(uint type, ushort language, ref Guid clsid,
                        ref Guid profile, IntPtr layout, uint flags);
}

[ComImport, Guid("AA80E801-2021-11D2-93E0-0060B067B86E"),
 InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface ITfThreadMgr
{
    [PreserveSig] int Activate(out uint clientId);
    [PreserveSig] int Deactivate();
}

sealed class MixEditor : Form, IMessageFilter
{
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern IntPtr LoadLibraryW(string path);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
    static extern IntPtr GetModuleHandleW(string path);
    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern IntPtr CreateWindowExW(uint exStyle, string cls, string text,
        uint style, int x, int y, int w, int h, IntPtr parent, IntPtr menu,
        IntPtr module, IntPtr param);
    [DllImport("user32.dll")] static extern IntPtr SetFocus(IntPtr hwnd);
    [DllImport("user32.dll")] static extern IntPtr GetFocus();
    [DllImport("user32.dll")] static extern bool MoveWindow(IntPtr hwnd,
        int x, int y, int w, int h, bool repaint);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern IntPtr SendMessageW(IntPtr hwnd, uint msg, IntPtr w, IntPtr l);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern int GetWindowTextLengthW(IntPtr hwnd);
    [DllImport("gdi32.dll")] static extern bool DeleteObject(IntPtr obj);

    readonly Label state = new Label();
    readonly Label counts = new Label();
    readonly Timer refresh = new Timer();
    IntPtr body, textFont;
    ITfThreadMgr thread;
    bool activated;
    int enters;
    string result = "Waiting for editor focus";

    MixEditor()
    {
        Text = "Mix Translation - TSF Test";
        StartPosition = FormStartPosition.CenterScreen;
        BackColor = Color.FromArgb(242, 247, 250);
        ForeColor = Color.FromArgb(26, 49, 70);
        Font = new Font("Segoe UI", 11);
        AutoScaleMode = AutoScaleMode.None;
        ClientSize = new Size(840, 425);
        MinimumSize = new Size(770, 365);
        Label heading = new Label();
        heading.Font = new Font("Segoe UI", 15, FontStyle.Bold);
        heading.Text = "Mix Translation   /   Native TSF editor";
        heading.SetBounds(22, 15, 700, 35);
        Controls.Add(heading);
        Label help = new Label();
        help.Text = "Type pinyin, then choose with Space or a number. No send action.\r\n" +
            "Ctrl+F7   Translation      Ctrl+F8   Preview      Ctrl+F10   Confirm      Esc   Cancel";
        help.SetBounds(23, 55, 740, 55);
        Controls.Add(help);
        state.ForeColor = Color.FromArgb(17, 100, 117);
        Controls.Add(state);
        Controls.Add(counts);
        refresh.Interval = 200;
        refresh.Tick += delegate { UpdateStatus(); };
    }

    protected override void OnShown(EventArgs e)
    {
        base.OnShown(e);
        if (LoadLibraryW(Path.Combine(Environment.SystemDirectory, "msftedit.dll")) == IntPtr.Zero)
            throw new System.ComponentModel.Win32Exception();
        // WS_CHILD | WS_VISIBLE | WS_VSCROLL | ES_MULTILINE | ES_AUTOVSCROLL | ES_WANTRETURN
        body = CreateWindowExW(0x200, "RICHEDIT50W", "", 0x50201044, 0, 0, 1, 1,
            Handle, new IntPtr(101), GetModuleHandleW(null), IntPtr.Zero);
        if (body == IntPtr.Zero) throw new System.ComponentModel.Win32Exception();
        using (Font font = new Font("Microsoft YaHei UI", 17)) textFont = font.ToHfont();
        SendMessageW(body, 0x30, textFont, new IntPtr(1)); // WM_SETFONT
        Application.AddMessageFilter(this);
        LayoutEditor();
        SetFocus(body);
        BeginInvoke(new Action(SelectMixProfile));
        refresh.Start();
    }

    void SelectMixProfile()
    {
        ITfInputProcessorProfileMgr profiles = null;
        try {
            thread = (ITfThreadMgr)Activator.CreateInstance(Type.GetTypeFromCLSID(
                new Guid("529A9E6B-6587-4F23-AB9E-9C7D683E3C50")));
            uint clientId;
            int hr = thread.Activate(out clientId);
            if (hr < 0) Marshal.ThrowExceptionForHR(hr);
            activated = true;
            profiles = (ITfInputProcessorProfileMgr)Activator.CreateInstance(Type.GetTypeFromCLSID(
                new Guid("33C53A50-F456-4884-B049-85FD643ECFED")));
            Guid service = new Guid("35F67E9D-A54D-4177-9697-8B0AB71A9E04");
            Guid mix = new Guid("7DE9EAF7-E317-4D6D-933E-54485B7441D4");
            // TF_IPPMF_FORPROCESS | TF_IPPMF_ENABLEPROFILE. No session or default changes.
            hr = profiles.ActivateProfile(1, 0x0804, ref service, ref mix, IntPtr.Zero, 0x10000001);
            result = "ActivateProfile  0x" + hr.ToString("X8");
        } catch (Exception ex) {
            result = "TSF error  0x" + Marshal.GetHRForException(ex).ToString("X8");
        } finally {
            if (profiles != null) Marshal.ReleaseComObject(profiles);
        }
        SetFocus(body);
        UpdateStatus();
    }

    void UpdateStatus()
    {
        string dll = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "x64", "PIMETextService.dll");
        state.Text = result + "       PIME DLL  " + (GetModuleHandleW(dll) != IntPtr.Zero ? "loaded" : "absent")
            + "       Editor focus  " + (GetFocus() == body ? "yes" : "no");
        counts.Text = "Characters   " + GetWindowTextLengthW(body) + "         Enter received   " + enters;
    }

    void LayoutEditor()
    {
        int w = ClientSize.Width, h = ClientSize.Height;
        MoveWindow(body, 24, 115, w - 48, h - 198, true);
        counts.SetBounds(23, h - 72, w - 46, 28);
        state.SetBounds(23, h - 42, w - 46, 28);
    }

    protected override void OnResize(EventArgs e)
    {
        base.OnResize(e);
        if (body != IntPtr.Zero && WindowState != FormWindowState.Minimized) LayoutEditor();
    }

    public bool PreFilterMessage(ref Message m)
    {
        // Count only Enter in this editor's own message loop.
        if (m.HWnd == body && (m.Msg == 0x100 || m.Msg == 0x104) && m.WParam.ToInt64() == 13)
            enters++;
        return false;
    }

    protected override void OnFormClosed(FormClosedEventArgs e)
    {
        Application.RemoveMessageFilter(this);
        refresh.Dispose();
        if (activated) thread.Deactivate();
        if (thread != null) Marshal.ReleaseComObject(thread);
        if (textFont != IntPtr.Zero) DeleteObject(textFont);
        base.OnFormClosed(e);
    }

    [STAThread]
    static void Main()
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Application.Run(new MixEditor());
    }
}
