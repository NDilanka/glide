using System;
using System.Drawing;
using System.IO;
using System.Runtime.InteropServices;
using System.Windows.Forms;

namespace Glide.NativeUiAutomation.Fixture
{
    internal sealed class TakeoverConsent : Form
    {
        private const uint RawInputCommand = 0x10000003; // RID_INPUT
        private const int InputMessage = 0x00ff; // WM_INPUT
        private readonly string directory;
        private readonly Label instructions;
        private bool registered;
        private bool observed;

        private TakeoverConsent(string directory)
        {
            this.directory = directory;
            Text = "Glide attended mouse takeover check";
            ClientSize = new Size(560, 218);
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            TopMost = true;

            instructions = new Label
            {
                Text = "This test opens a disposable Glide window and prepares a button action. " +
                    "After you consent, wait for the movement instruction and move a physical mouse " +
                    "inside this window to cancel the action. The test records only whether movement " +
                    "revoked the pending action. Close this window to cancel the test.",
                Location = new Point(20, 20),
                Size = new Size(520, 126)
            };
            var consent = new Button
            {
                Text = "I consent and will use a physical mouse",
                Location = new Point(20, 158),
                Size = new Size(320, 38)
            };
            consent.Click += (sender, args) =>
            {
                consent.Enabled = false;
                instructions.Text = "Preparing a disposable background action. Wait for the movement instruction.";
                Mark("consent");
            };
            Controls.Add(instructions);
            Controls.Add(consent);

            var poll = new Timer { Interval = 50 };
            poll.Tick += (sender, args) =>
            {
                if (!registered && !observed && File.Exists(Path.Combine(directory, "armed")))
                {
                    registered = RegisterMouse(0, Handle);
                    if (!registered)
                    {
                        Mark("registration-failed");
                        Close();
                        return;
                    }
                    instructions.Text = "Action pending. Move your physical mouse inside this window now.";
                }
            };
            poll.Start();
            var deadline = new Timer { Interval = 110000 };
            deadline.Tick += (sender, args) => Close();
            deadline.Start();
            FormClosed += (sender, args) =>
            {
                if (registered)
                    RegisterMouse(1, IntPtr.Zero); // RIDEV_REMOVE
                poll.Dispose();
                deadline.Dispose();
            };
        }

        protected override void WndProc(ref Message message)
        {
            // RIM_INPUT restricts the observation to this application's foreground input.
            if (registered && message.Msg == InputMessage && message.WParam == IntPtr.Zero &&
                GetForegroundWindow() == Handle &&
                ClientRectangle.Contains(PointToClient(Cursor.Position)) &&
                HasDeviceMotion(message.LParam))
            {
                registered = false;
                observed = true;
                RegisterMouse(1, IntPtr.Zero); // RIDEV_REMOVE
                instructions.Text = "Mouse movement received. Verifying the pending action was revoked.";
                Mark("takeover");
            }
            base.WndProc(ref message);
        }

        private static bool HasDeviceMotion(IntPtr rawInput)
        {
            uint size = 0;
            uint headerSize = (uint)Marshal.SizeOf(typeof(RawHeader));
            uint motionSize = (uint)Marshal.SizeOf(typeof(RawMouse));
            if (GetRawInputData(rawInput, RawInputCommand, IntPtr.Zero, ref size, headerSize) != 0 ||
                size != headerSize + motionSize)
                return false;
            IntPtr buffer = Marshal.AllocHGlobal((int)size);
            try
            {
                if (GetRawInputData(rawInput, RawInputCommand, buffer, ref size, headerSize) != size)
                    return false;
                var header = (RawHeader)Marshal.PtrToStructure(buffer, typeof(RawHeader));
                if (header.Type != 0 || header.Device == IntPtr.Zero)
                    return false;
                var mouse = (RawMouse)Marshal.PtrToStructure(
                    IntPtr.Add(buffer, (int)headerSize), typeof(RawMouse));
                return (mouse.Flags & 1) == 0 && (mouse.X != 0 || mouse.Y != 0);
            }
            finally
            {
                Marshal.FreeHGlobal(buffer);
            }
        }

        private static bool RegisterMouse(uint flags, IntPtr handle)
        {
            // Generic Desktop mouse with standard foreground delivery.
            var device = new RawDevice { UsagePage = 1, Usage = 2, Flags = flags, Target = handle };
            return RegisterRawInputDevices(new[] { device }, 1, (uint)Marshal.SizeOf(typeof(RawDevice)));
        }

        private void Mark(string name)
        {
            using (File.Create(Path.Combine(directory, name))) { }
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct RawDevice
        {
            internal ushort UsagePage;
            internal ushort Usage;
            internal uint Flags;
            internal IntPtr Target;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct RawHeader
        {
            internal uint Type;
            internal uint Size;
            internal IntPtr Device;
            internal IntPtr Parameter;
        }

        [StructLayout(LayoutKind.Explicit, Size = 24)]
        private struct RawMouse
        {
            [FieldOffset(0)] internal ushort Flags;
            [FieldOffset(12)] internal int X;
            [FieldOffset(16)] internal int Y;
        }

        [DllImport("user32.dll")]
        private static extern bool RegisterRawInputDevices([In] RawDevice[] devices, uint count, uint size);
        [DllImport("user32.dll")]
        private static extern uint GetRawInputData(
            IntPtr rawInput, uint command, IntPtr buffer, ref uint size, uint headerSize);
        [DllImport("user32.dll")]
        private static extern IntPtr GetForegroundWindow();

        [STAThread]
        public static void Main(string[] args)
        {
            if (args.Length != 1)
                return;
            Application.SetUnhandledExceptionMode(UnhandledExceptionMode.ThrowException);
            Application.EnableVisualStyles();
            Application.Run(new TakeoverConsent(args[0]));
        }
    }
}
