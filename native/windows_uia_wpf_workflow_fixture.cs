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
    internal sealed class WpfWorkflow : Window
    {
        private readonly string statePath;
        private readonly Canvas canvas = new Canvas();
        private readonly TextBox selected;
        private readonly TextBox receipt;
        private Button confirm;
        private int confirmations;

        private WpfWorkflow(string title, string statePath)
        {
            Title = title;
            this.statePath = statePath;
            Content = canvas;
            Width = 460;
            Height = 225;
            WindowStyle = WindowStyle.ToolWindow;
            ResizeMode = ResizeMode.NoResize;
            ShowInTaskbar = false;
            ShowActivated = false;
            Left = SystemParameters.WorkArea.Left + 24;
            Top = SystemParameters.WorkArea.Top + 48;

            selected = AddReadback("Selected item", "None", 16);
            receipt = AddReadback("Confirmation receipt", "None", 48);
            AddButton("Choose Cobalt", 16, 84, () => Choose("Cobalt"));
            AddButton("Choose Quartz", 230, 84, () => Choose("Quartz"));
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
            SetWindowLong(handle, extendedStyle, GetWindowLong(handle, extendedStyle) | 0x08000000); // WS_EX_NOACTIVATE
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

        private void Choose(string item)
        {
            Button previous = confirm;
            confirm = AddButton("Confirm item", 16, 124, () =>
            {
                confirmations++;
                receipt.Text = item + ":" + confirmations.ToString(CultureInfo.InvariantCulture);
                WriteState();
            });
            if (previous != null)
                canvas.Children.Remove(previous);
            selected.Text = item;
            canvas.UpdateLayout();
            WriteState();
        }

        private void AddControl(FrameworkElement control, string name, int left, int top)
        {
            AutomationProperties.SetName(control, name);
            Canvas.SetLeft(control, left);
            Canvas.SetTop(control, top);
            canvas.Children.Add(control);
        }

        private TextBox AddReadback(string name, string value, int top)
        {
            var box = new TextBox { IsReadOnly = true, Width = 422, Text = value };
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

        private void WriteState()
        {
            string next = statePath + ".next";
            File.WriteAllLines(next, new[] { selected.Text, receipt.Text });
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
            app.Run(new WpfWorkflow(args[0], args[1]));
        }
    }
}
