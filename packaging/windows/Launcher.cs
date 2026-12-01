using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Text;
using System.Threading;
using System.Windows.Forms;

[assembly: AssemblyCompany("mendozie")]
[assembly: AssemblyProduct("SafeFlow")]
[assembly: AssemblyTitle("SafeFlow")]
[assembly: AssemblyDescription("Локальная антифрод-лаборатория SafeFlow")]
[assembly: AssemblyCopyright("© mendozie")]

namespace SafeFlow.Desktop
{
    internal static class BankAddress
    {
        internal static bool TryRead(string text, out Uri address)
        {
            return Uri.TryCreate(text, UriKind.Absolute, out address)
                && address.Scheme == "http" && address.Host == "127.0.0.1" && address.Port > 0
                && address.UserInfo.Length == 0 && address.PathAndQuery == "/" && address.Fragment.Length == 0;
        }
    }

    internal static class Program
    {
        [STAThread]
        private static void Main()
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            bool first;
            using (var reopen = new EventWaitHandle(false, EventResetMode.AutoReset, @"Local\SafeFlowDesktopOpen"))
            using (var single = new Mutex(false, @"Local\SafeFlowDesktopBeta", out first))
            {
                if (!first)
                {
                    reopen.Set();
                    return;
                }
                using (var window = new BankWindow(reopen))
                    Application.Run(window);
            }
        }
    }

    internal sealed class BankWindow : Form
    {
        private readonly string install = AppDomain.CurrentDomain.BaseDirectory;
        private readonly string profile = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "SafeFlow");
        private readonly Label status = new Label { Name = "statusText", AutoSize = true, MaximumSize = new Size(420, 0) };
        private readonly TextBox password = new TextBox {
            Name = "demoPassword", UseSystemPasswordChar = true, Width = 235, AccessibleName = "Пароль demo"
        };
        private readonly FlowLayoutPanel prompt = new FlowLayoutPanel { AutoSize = true, Visible = false, WrapContents = false };
        private readonly Button confirm = MakeButton("confirmPassword", "Продолжить");
        private readonly Button open = MakeButton("openBank", "Открыть банк");
        private readonly Button stop = MakeButton("stopBank", "Остановить стенд");
        private readonly Button log = MakeButton("openLog", "Открыть журнал");
        private readonly CheckBox model = new CheckBox {
            Name = "useB179", Text = "B179 для новых песочниц при следующем запуске",
            AutoSize = true, Margin = new Padding(3, 5, 0, 10)
        };
        private readonly System.Windows.Forms.Timer activation = new System.Windows.Forms.Timer { Interval = 250 };
        private Process child;
        private StreamWriter input;
        private Uri address;
        private bool stopping;
        private bool closing;
        private bool failed;
        private bool passwordRequested;

        private static Button MakeButton(string name, string text)
        {
            return new Button { Name = name, Text = text, AutoSize = true, Padding = new Padding(5, 3, 5, 3) };
        }

        internal BankWindow(EventWaitHandle reopen)
        {
            Text = "SafeFlow";
            Font = SystemFonts.MessageBoxFont;
            Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
            AutoScaleMode = AutoScaleMode.Font;
            AutoSize = true;
            AutoSizeMode = AutoSizeMode.GrowAndShrink;
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            BackColor = Color.White;

            var panel = new TableLayoutPanel {
                AutoSize = true, ColumnCount = 1, Dock = DockStyle.Fill, Padding = new Padding(18)
            };
            Controls.Add(panel);
            var header = new FlowLayoutPanel { AutoSize = true, WrapContents = false, Margin = new Padding(0, 0, 0, 8) };
            header.Controls.Add(new PictureBox { Image = Icon.ToBitmap(), Size = new Size(34, 34), SizeMode = PictureBoxSizeMode.Zoom });
            header.Controls.Add(new Label {
                Text = "SafeFlow", AutoSize = true, ForeColor = Color.FromArgb(32, 87, 67),
                Font = new Font("Segoe UI", 17, FontStyle.Bold)
            });
            panel.Controls.Add(header);
            status.Margin = new Padding(3, 4, 3, 9);
            panel.Controls.Add(status);
            prompt.Controls.AddRange(new Control[] {password, confirm});
            panel.Controls.Add(prompt);
            model.Checked = File.Exists(Path.Combine(profile, "b179.enabled"));
            panel.Controls.Add(model);
            var actions = new FlowLayoutPanel { AutoSize = true, WrapContents = false };
            actions.Controls.AddRange(new Control[] {open, stop, log});
            panel.Controls.Add(actions);

            model.CheckedChanged += delegate { SaveModelPreference(); };
            confirm.Click += delegate { SubmitPassword(); };
            open.Click += delegate { if (child == null) StartBank(); else OpenBrowser(); };
            stop.Click += delegate { StopBank(); };
            log.Click += delegate { OpenLog(); };
            FormClosing += delegate(object sender, FormClosingEventArgs e) {
                if (child == null) return;
                e.Cancel = true;
                closing = true;
                StopBank();
            };
            activation.Tick += delegate {
                if (!reopen.WaitOne(0)) return;
                if (WindowState == FormWindowState.Minimized) WindowState = FormWindowState.Normal;
                Activate();
                if (address != null) OpenBrowser();
            };
            Shown += delegate { activation.Start(); StartBank(); };
            FormClosed += delegate { activation.Dispose(); };
        }

        private void SaveModelPreference()
        {
            string path = Path.Combine(profile, "b179.enabled");
            try
            {
                Directory.CreateDirectory(profile);
                if (model.Checked) File.WriteAllText(path, "enabled");
                else File.Delete(path);
            }
            catch (Exception e) { status.Text = "Не удалось сохранить выбор модели. " + e.Message; }
        }

        private void StartBank()
        {
            if (child != null) return;
            stopping = closing = failed = passwordRequested = false;
            open.Text = "Открыть банк";
            open.Enabled = false;
            stop.Enabled = true;
            status.Text = "Подготавливаем учебный банк…";
            var info = new ProcessStartInfo {
                FileName = Path.Combine(install, "python", "python.exe"), Arguments = "-B -u -m desktop.runtime",
                WorkingDirectory = Path.Combine(install, "app"), UseShellExecute = false, CreateNoWindow = true,
                RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8
            };
            if (model.Checked)
                info.EnvironmentVariables["SAFEFLOW_FINANCIAL_DEPLOYMENT"] =
                    Path.Combine(install, "app", "artifacts", "financial-policy", "b179", "deployment.json");
            else info.EnvironmentVariables.Remove("SAFEFLOW_FINANCIAL_DEPLOYMENT");
            try
            {
                child = Process.Start(info);
                input = new StreamWriter(child.StandardInput.BaseStream, new UTF8Encoding(false)) {
                    AutoFlush = true, NewLine = "\n"
                };
                Process running = child;
                running.ErrorDataReceived += delegate(object sender, DataReceivedEventArgs e) {
                    if (!String.IsNullOrEmpty(e.Data)) WriteDiagnostic(e.Data);
                };
                running.BeginErrorReadLine();
                var reader = new Thread(delegate() { ReadEvents(running); }) { IsBackground = true };
                reader.Start();
            }
            catch (Exception e)
            {
                WriteDiagnostic(e.Message);
                if (child != null) child.Dispose();
                child = null;
                EndRun(-1);
            }
        }

        private void ReadEvents(Process process)
        {
            int code = -1;
            try
            {
                string line;
                while ((line = process.StandardOutput.ReadLine()) != null)
                {
                    string message = line;
                    BeginInvoke(new Action(delegate { Receive(message); }));
                }
                process.WaitForExit();
                code = process.ExitCode;
            }
            catch (IOException e) { WriteDiagnostic(e.Message); }
            BeginInvoke(new Action(delegate { EndRun(code); }));
        }

        private void Receive(string line)
        {
            if (stopping) return;
            if (line.StartsWith("STATUS ", StringComparison.Ordinal)) status.Text = line.Substring(7);
            else if (line == "PASSWORD")
            {
                if (!passwordRequested)
                    status.Text = "Придумайте пароль для входа под именем demo (от 10 символов).";
                passwordRequested = true;
                prompt.Visible = true;
                AcceptButton = confirm;
                password.Focus();
            }
            else if (line.StartsWith("READY ", StringComparison.Ordinal))
            {
                Uri endpoint;
                if (!BankAddress.TryRead(line.Substring(6), out endpoint))
                {
                    WriteDiagnostic("Runtime returned an invalid bank address.");
                    StopBank();
                    return;
                }
                address = endpoint;
                status.Text = "Банк работает. Войдите под именем demo.";
                open.Enabled = true;
                AcceptButton = open;
                OpenBrowser();
            }
            else if (line.StartsWith("ERROR ", StringComparison.Ordinal))
            {
                failed = true;
                status.Text = line.Substring(6);
            }
        }

        private void SubmitPassword()
        {
            if (input == null || !prompt.Visible) return;
            string value = password.Text;
            if (value.Length < 10 || value.Length > 128 || value.IndexOfAny(new[] {'\r', '\n'}) >= 0)
            {
                status.Text = "Введите пароль длиной от 10 до 128 символов в одну строку.";
                password.Focus();
                return;
            }
            password.Clear();
            prompt.Visible = false;
            AcceptButton = null;
            try
            {
                input.WriteLine("PASSWORD " + value);
                status.Text = "Создаём учебные счета…";
            }
            catch (IOException e) { WriteDiagnostic(e.Message); }
        }

        private void StopBank()
        {
            if (child == null || stopping) return;
            stopping = true;
            address = null;
            open.Enabled = stop.Enabled = prompt.Visible = false;
            password.Clear();
            AcceptButton = null;
            status.Text = "Останавливаем стенд…";
            try { if (input != null) { input.WriteLine("STOP"); input.Close(); } }
            catch (IOException e) { WriteDiagnostic(e.Message); }
            input = null;
        }

        private void EndRun(int code)
        {
            if (input != null) { try { input.Close(); } catch (IOException) { } }
            input = null;
            if (child != null) child.Dispose();
            child = null;
            address = null;
            password.Clear();
            prompt.Visible = stop.Enabled = false;
            open.Text = "Запустить стенд";
            open.Enabled = true;
            AcceptButton = open;
            if (!failed) status.Text = code == 0 && stopping
                ? "Стенд остановлен. История сохранена."
                : "Стенд не запустился или завершился с ошибкой. Откройте журнал.";
            if (closing) Close();
        }

        private void OpenBrowser()
        {
            if (address == null) return;
            try { Process.Start(new ProcessStartInfo(address.AbsoluteUri) { UseShellExecute = true }); }
            catch (Exception) { status.Text = "Откройте банк в браузере по адресу " + address.AbsoluteUri; }
        }

        private string Logs { get { return Path.Combine(profile, "logs"); } }

        private void WriteDiagnostic(string detail)
        {
            try
            {
                Directory.CreateDirectory(Logs);
                File.AppendAllText(Path.Combine(Logs, "launcher.log"), DateTime.Now.ToString("s") + " " + detail + Environment.NewLine);
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }

        private void OpenLog()
        {
            string path = Path.Combine(Logs, "desktop.log");
            string launcherLog = Path.Combine(Logs, "launcher.log");
            if (!File.Exists(path) || (File.Exists(launcherLog) && File.GetLastWriteTimeUtc(launcherLog) > File.GetLastWriteTimeUtc(path)))
                path = launcherLog;
            if (!File.Exists(path)) { status.Text = "У этой установки ещё нет записей в журнале."; return; }
            try { Process.Start(Path.Combine(Environment.SystemDirectory, "notepad.exe"), "\"" + path + "\""); }
            catch (Exception) { status.Text = "Журнал находится в " + path; }
        }
    }
}
