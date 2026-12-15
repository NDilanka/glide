using System;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Windows.Forms;

namespace Glide.NativeUiAutomation.Fixture
{
    internal sealed class Probe : Form
    {
        private readonly string statePath;
        private readonly bool foregroundValue;
        private readonly TextBox input;
        private readonly TextBox result;
        private Button replaceable;
        private Form duplicate;
        private int applied;

        private Probe(string title, string statePath, bool foregroundValue = false)
        {
            Text = title;
            this.statePath = statePath;
            this.foregroundValue = foregroundValue;
            AutoScaleMode = AutoScaleMode.None;
            ClientSize = new Size(460, 280);
            FormBorderStyle = FormBorderStyle.FixedToolWindow;
            ShowInTaskbar = false;
            StartPosition = FormStartPosition.Manual;
            Location = new Point(Screen.PrimaryScreen.WorkingArea.Left + 24,
                Screen.PrimaryScreen.WorkingArea.Top + 48);

            input = AddText("Glide input", 16, false);
            result = AddText("Glide result", 48, true);
            result.Text = "applied:0";
            input.TextChanged += (sender, args) => WriteState();
            AddButton("Apply sample", 16, 80, () =>
            {
                applied++;
                result.Text = "applied:" + applied.ToString(CultureInfo.InvariantCulture);
                WriteState();
            });
            AddButton("Disabled sample", 230, 80, Unexpected).Enabled = false;
            AddButton("Ambiguous sample", 16, 120, Unexpected);
            AddButton("Ambiguous sample", 230, 120, Unexpected);

            replaceable = AddButton("Replaceable sample", 16, 160, Unexpected);
            AddButton("Replace sample", 230, 160, () =>
            {
                Button previous = replaceable;
                replaceable = AddButton("Replaceable sample", 16, 160, Unexpected);
                IntPtr newHandle = replaceable.Handle;
                if (newHandle == previous.Handle)
                    throw new InvalidOperationException("Fixture replacement reused a live handle.");
                Controls.Remove(previous);
                previous.Dispose();
                WriteState();
                File.WriteAllText(statePath + ".replaced", "ready");
            });
            AddButton("Duplicate window", 16, 200, () =>
            {
                if (duplicate == null)
                {
                    duplicate = new Probe(Text, statePath + ".duplicate");
                    duplicate.Show();
                }
            });
            var password = AddText("Protected sample", 240, true);
            password.UseSystemPasswordChar = true;
            password.Text = "synthetic-hidden";
            if (foregroundValue)
            {
                ClientSize = new Size(460, 358);
                var instructions = new Label
                {
                    Text = "Click to approve writing Glide sample 42 into this disposable window. " +
                        "Keep the window focused and the pointer still until it closes.",
                    Location = new Point(16, 268),
                    Size = new Size(428, 40)
                };
                Controls.Add(instructions);
                Button approval = null;
                approval = AddButton("Approve writing Glide sample 42", 16, 310, () =>
                {
                    instructions.Text = "Approved. Keep this window focused and the pointer still until it closes.";
                    approval.Enabled = false;
                    File.WriteAllText(statePath + ".consent", "approved");
                });
                approval.Width = 280;
            }
            Shown += (sender, args) => WriteState();
            Activated += (sender, args) => File.WriteAllText(statePath + ".activated", "foreground");

            var lifetime = new Timer { Interval = 90000 };
            lifetime.Tick += (sender, args) => Close();
            FormClosed += (sender, args) => lifetime.Dispose();
            lifetime.Start();
        }

        protected override bool ShowWithoutActivation
        {
            get { return true; }
        }

        protected override CreateParams CreateParams
        {
            get
            {
                CreateParams parameters = base.CreateParams;
                if (!foregroundValue)
                    parameters.ExStyle |= 0x08000000; // WS_EX_NOACTIVATE
                return parameters;
            }
        }

        protected override void WndProc(ref Message message)
        {
            if (!foregroundValue && message.Msg == 0x0021) // WM_MOUSEACTIVATE
            {
                message.Result = (IntPtr)4; // MA_NOACTIVATEANDEAT
                return;
            }
            base.WndProc(ref message);
        }

        private TextBox AddText(string name, int top, bool readOnly)
        {
            var box = new TextBox
            {
                AccessibleName = name,
                ReadOnly = readOnly,
                Location = new Point(16, top),
                Width = 422
            };
            Controls.Add(box);
            return box;
        }

        private Button AddButton(string name, int left, int top, Action action)
        {
            var button = new Button
            {
                Text = name,
                AccessibleName = name,
                Location = new Point(left, top),
                Size = new Size(205, 30)
            };
            button.Click += (sender, args) => action();
            Controls.Add(button);
            return button;
        }

        private void Unexpected()
        {
            File.WriteAllText(statePath + ".unexpected", "unexpected");
        }

        private void WriteState()
        {
            string next = statePath + ".next";
            File.WriteAllLines(next, new[] { input.Text, result.Text });
            if (File.Exists(statePath))
                File.Replace(next, statePath, null);
            else
                File.Move(next, statePath);
        }

        [STAThread]
        public static void Main(string[] args)
        {
            bool foreground = args.Length == 3 && args[2] == "foreground-value";
            if (args.Length != 2 && !foreground)
                return;
            AppContext.SetSwitch("Switch.UseLegacyAccessibilityFeatures", false);
            AppContext.SetSwitch("Switch.UseLegacyAccessibilityFeatures.2", false);
            AppContext.SetSwitch("Switch.UseLegacyAccessibilityFeatures.3", false);
            Application.SetUnhandledExceptionMode(UnhandledExceptionMode.ThrowException);
            Application.EnableVisualStyles();
            Application.Run(new Probe(args[0], args[1], foreground));
        }
    }
}
