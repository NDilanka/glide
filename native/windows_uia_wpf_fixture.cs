using System;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Interop;
using System.Windows.Threading;

namespace Glide.NativeUiAutomation.Fixture
{
    internal sealed class WpfProbe : Window
    {
        private readonly string statePath;
        private readonly Canvas canvas = new Canvas();
        private readonly TextBox input;
        private readonly TextBox result;
        private Button replaceable;
        private Window duplicate;
        private int applied;

        private WpfProbe(string title, string statePath)
        {
            Title = title;
            this.statePath = statePath;
            Content = canvas;
            Width = 460;
            Height = 305;
            WindowStyle = WindowStyle.ToolWindow;
            ResizeMode = ResizeMode.NoResize;
            ShowInTaskbar = false;
            ShowActivated = false;
            Left = SystemParameters.WorkArea.Left + 24;
            Top = SystemParameters.WorkArea.Top + 48;

            input = AddEdit("Glide input", 16, false);
            result = AddEdit("Glide result", 48, true);
            result.Text = "applied:0";
            input.TextChanged += (sender, args) => WriteState();
            AddButton("Apply sample", 16, 80, () =>
            {
                applied++;
                result.Text = "applied:" + applied.ToString(CultureInfo.InvariantCulture);
                WriteState();
            });
            AddButton("Disabled sample", 230, 80, Unexpected).IsEnabled = false;
            AddButton("Ambiguous sample", 16, 120, Unexpected);
            AddButton("Ambiguous sample", 230, 120, Unexpected);
            replaceable = AddButton("Replaceable sample", 16, 160, Unexpected);
            AddButton("Replace sample", 230, 160, () =>
            {
                Button previous = replaceable;
                replaceable = AddButton("Replaceable sample", 16, 160, Unexpected);
                canvas.Children.Remove(previous);
                File.WriteAllText(statePath + ".replaced", "ready");
            });
            AddButton("Duplicate window", 16, 200, () =>
            {
                if (duplicate == null)
                {
                    duplicate = new WpfProbe(Title, statePath + ".duplicate");
                    duplicate.Show();
                }
            });
            AddControl(new PasswordBox { Password = "synthetic-hidden", Width = 422 },
                "Protected sample", 16, 240);
            ContentRendered += (sender, args) => WriteState();
            Activated += (sender, args) => File.WriteAllText(statePath + ".activated", "foreground");

            var lifetime = new DispatcherTimer { Interval = TimeSpan.FromSeconds(90) };
            lifetime.Tick += (sender, args) => Close();
            Closed += (sender, args) => lifetime.Stop();
            lifetime.Start();
        }

        protected override void OnSourceInitialized(EventArgs args)
        {
            base.OnSourceInitialized(args);
            IntPtr handle = new WindowInteropHelper(this).Handle;
            const int extendedStyle = -20; // GWL_EXSTYLE
            SetWindowLong(handle, extendedStyle, GetWindowLong(handle, extendedStyle) | 0x08000000);
            HwndSource.FromHwnd(handle).AddHook(PreventMouseActivation);
        }

        private static IntPtr PreventMouseActivation(
            IntPtr handle, int message, IntPtr wparam, IntPtr lparam, ref bool handled)
        {
            if (message == 0x0021) // WM_MOUSEACTIVATE
            {
                handled = true;
                return (IntPtr)4; // MA_NOACTIVATEANDEAT
            }
            return IntPtr.Zero;
        }

        [DllImport("user32.dll", EntryPoint = "GetWindowLongW")]
        private static extern int GetWindowLong(IntPtr handle, int index);

        [DllImport("user32.dll", EntryPoint = "SetWindowLongW")]
        private static extern int SetWindowLong(IntPtr handle, int index, int value);

        private void AddControl(FrameworkElement control, string name, int left, int top)
        {
            AutomationProperties.SetName(control, name);
            Canvas.SetLeft(control, left);
            Canvas.SetTop(control, top);
            canvas.Children.Add(control);
        }

        private TextBox AddEdit(string name, int top, bool readOnly)
        {
            var box = new TextBox { IsReadOnly = readOnly, Width = 422 };
            AddControl(box, name, 16, top);
            return box;
        }

        private Button AddButton(string name, int left, int top, Action action)
        {
            var button = new Button { Content = name, Width = 205, Height = 30 };
            button.Click += (sender, args) => action();
            AddControl(button, name, left, top);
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
            if (args.Length != 2)
                return;
            var app = new Application { ShutdownMode = ShutdownMode.OnMainWindowClose };
            app.Run(new WpfProbe(args[0], args[1]));
        }
    }
}
