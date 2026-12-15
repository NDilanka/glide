using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Automation;

namespace Glide.NativeUiAutomation
{
    public enum Operation { Invoke, SetValue, ReadValue }
    public enum Mode { Background, Foreground, QualifiedBackground }

    public sealed class Rejected : InvalidOperationException
    {
        public string Code { get; private set; }

        internal Rejected(string code) : base(code)
        {
            Code = code;
        }
    }

    public sealed class Control
    {
        public string Name { get; private set; }
        public string Role { get; private set; }
        public bool Enabled { get; private set; }
        public bool CanInvoke { get; private set; }
        public bool CanSetValue { get; private set; }
        public bool CanReadValue { get; private set; }

        internal Control(string name, string role, bool enabled, bool invoke, bool read, bool write)
        {
            Name = name;
            Role = role;
            Enabled = enabled;
            CanInvoke = invoke;
            CanReadValue = read;
            CanSetValue = write;
        }
    }

    public sealed class Selection
    {
        internal readonly Session Owner;
        internal readonly Operation Operation;
        internal readonly int[] RuntimeId;
        internal readonly int Handle;
        internal readonly long Issued;
        internal int Consumed;
        public Control Control { get; private set; }

        internal Selection(Session owner, Operation operation, Control control,
            AutomationElement element, long issued)
        {
            Owner = owner;
            Operation = operation;
            Control = control;
            RuntimeId = element.GetRuntimeId();
            Handle = element.Current.NativeWindowHandle;
            Issued = issued;
        }
    }

    public sealed partial class Session
    {
        private const int MaxDepth = 24;
        private const int MaxElements = 512;
        private readonly int pid;
        private readonly long started;
        private readonly int threadId;
        private readonly IntPtr window;
        private readonly string title;
        private readonly int[] rootId;
        private readonly TimeSpan maxAge;
        private readonly Mode mode;
        private int stopped;

        private sealed class Match
        {
            internal AutomationElement Element;
            internal Control Control;
            internal InvokePattern Invoke;
            internal ValuePattern Value;
        }

        private Session(Process authorizedProcess, string exactTitle, TimeSpan age, Mode mode)
        {
            if (authorizedProcess == null)
                throw new ArgumentNullException("authorizedProcess");
            if (String.IsNullOrWhiteSpace(exactTitle) || exactTitle.Length > 256)
                throw new ArgumentException("An exact window title is required.", "exactTitle");
            if (age <= TimeSpan.Zero || age > TimeSpan.FromSeconds(30))
                throw new ArgumentOutOfRangeException("age");
            if (mode != Mode.Background && mode != Mode.Foreground && mode != Mode.QualifiedBackground)
                throw new ArgumentOutOfRangeException("mode");
            if (Thread.CurrentThread.GetApartmentState() != ApartmentState.MTA)
                throw new Rejected("mta-required");
            pid = authorizedProcess.Id;
            if (pid == Process.GetCurrentProcess().Id)
                throw new Rejected("separate-process-required");
            if (authorizedProcess.HasExited)
                throw new Rejected("process-stale");
            started = authorizedProcess.StartTime.ToUniversalTime().Ticks;
            threadId = Thread.CurrentThread.ManagedThreadId;
            title = exactTitle;
            maxAge = age;
            this.mode = mode;
            CheckProcess();
            window = Native.UniqueWindow(pid, title);
            if (mode == Mode.Foreground && Native.Foreground() != window)
                throw new Rejected("exact-foreground-required");
            rootId = Root().GetRuntimeId();
            CheckWindow();
        }

        public static Session Open(Process authorizedProcess, string exactWindowTitle, TimeSpan maxAge)
        {
            return Open(authorizedProcess, exactWindowTitle, maxAge, Mode.Background);
        }

        public static Session Open(Process authorizedProcess, string exactWindowTitle, TimeSpan maxAge, Mode mode)
        {
            return new Session(authorizedProcess, exactWindowTitle, maxAge, mode);
        }

        // A stopped session cannot be reused. Stop may be called from any thread.
        public void Stop()
        {
            Interlocked.Exchange(ref stopped, 1);
        }

        public Control[] Discover()
        {
            return Scan(null).Select(candidate => candidate.Control).ToArray();
        }

        public Selection Locate(string exactName, Operation operation)
        {
            CheckName(exactName);
            CheckLive();
            CheckMode(operation);
            long issued = Stopwatch.GetTimestamp();
            Match match = Unique(exactName, operation);
            CheckOperation(match.Control, operation);
            return new Selection(this, operation, match.Control, match.Element, issued);
        }

        public void Invoke(Selection selection)
        {
            Mutate(selection, Operation.Invoke, null);
        }

        public string SetValue(Selection selection, string value)
        {
            if (value == null || Encoding.UTF8.GetByteCount(value) > 512 || value.Any(Char.IsControl))
                throw new Rejected("invalid-value");
            return Mutate(selection, Operation.SetValue, value);
        }

        public string ReadValue(string exactName)
        {
            CheckName(exactName);
            Match match = Unique(exactName, Operation.ReadValue);
            CheckOperation(match.Control, Operation.ReadValue);
            CheckWindow();
            return match.Value.Current.Value;
        }

        private string Mutate(Selection selection, Operation operation, string value)
        {
            CheckLive();
            CheckMode(operation);
            if (selection == null || selection.Owner != this || selection.Operation != operation)
                throw new Rejected("wrong-selection");
            if (Interlocked.Exchange(ref selection.Consumed, 1) != 0)
                throw new Rejected("consumed");
            CheckAge(selection);
            Match current = Current(selection);
            if (mode == Mode.Background || (mode == Mode.QualifiedBackground &&
                !String.Equals(current.Element.Current.FrameworkId, "WPF", StringComparison.Ordinal)))
                throw new Rejected("background-provider-unqualified");
            long[] desktop;
            using (var invocation = mode == Mode.QualifiedBackground ?
                BackgroundInvocation.Prepare(window, pid, selection.Control.Name, selection.RuntimeId) : null)
            {
                CheckWindow();
                desktop = Native.DesktopSample();
                IntPtr foreground = new IntPtr(desktop[0]);
                int foregroundPid = Native.OwnerPid(foreground);
                if (mode == Mode.Foreground && (foreground != window || foregroundPid != pid))
                    throw new Rejected("exact-foreground-required");
                if (mode == Mode.QualifiedBackground && (foregroundPid == 0 || foregroundPid == pid))
                    throw new Rejected("target-foreground-or-unavailable");

                // Final cancellation check before crossing into the provider.
                CheckAge(selection);
                CheckLive();
                try
                {
                    if (invocation != null)
                        invocation.Invoke();
                    else if (operation == Operation.Invoke)
                        current.Invoke.Invoke();
                    else
                        current.Value.SetValue(value);
                }
                catch (Exception)
                {
                    Stop();
                    throw new Rejected("dispatch-uncertain");
                }
            }

            try
            {
                CheckDesktop(desktop);
                if (operation == Operation.Invoke)
                    return null; // The caller verifies a separate app-specific effect.
                string observed = Current(selection).Value.Current.Value;
                if (!String.Equals(observed, value, StringComparison.Ordinal))
                    throw new Rejected("effect-unverified");
                CheckDesktop(desktop);
                return observed;
            }
            catch
            {
                Stop();
                throw;
            }
        }

        private void CheckMode(Operation operation)
        {
            if (operation == Operation.SetValue && mode != Mode.Foreground)
                throw new Rejected("foreground-approval-required");
        }

        private void CheckDesktop(long[] before)
        {
            long[] after = Native.DesktopSample();
            if (after[0] != before[0])
            {
                int foregroundPid = Native.OwnerPid(new IntPtr(after[0]));
                if (foregroundPid == pid)
                    throw new Rejected("target-became-foreground-after-dispatch");
                throw new Rejected("foreground-changed-after-dispatch");
            }
            if (after[1] != before[1] || after[2] != before[2])
                throw new Rejected("pointer-changed-after-dispatch");
        }

        private Match Current(Selection selection)
        {
            Match match = Unique(selection.Control.Name, selection.Operation);
            CheckOperation(match.Control, selection.Operation);
            if (match.Control.Role != selection.Control.Role ||
                match.Element.Current.NativeWindowHandle != selection.Handle ||
                !match.Element.GetRuntimeId().SequenceEqual(selection.RuntimeId))
                throw new Rejected("stale-control");
            return match;
        }

        private void CheckAge(Selection selection)
        {
            double seconds = (Stopwatch.GetTimestamp() - selection.Issued) / (double)Stopwatch.Frequency;
            if (seconds >= maxAge.TotalSeconds)
                throw new Rejected("expired");
        }

        private static void CheckName(string name)
        {
            if (String.IsNullOrWhiteSpace(name) || Encoding.UTF8.GetByteCount(name) > 96 ||
                name.Any(Char.IsControl))
                throw new ArgumentException("An exact accessible name is required.", "name");
        }

        private static void CheckOperation(Control control, Operation operation)
        {
            if (!control.Enabled)
                throw new Rejected("disabled");
            if ((operation == Operation.Invoke && control.CanInvoke) ||
                (operation == Operation.SetValue && control.CanSetValue) ||
                (operation == Operation.ReadValue && control.CanReadValue))
                return;
            throw new Rejected("unsupported");
        }

        private Match Unique(string name, Operation operation)
        {
            if (operation != Operation.Invoke && operation != Operation.SetValue &&
                operation != Operation.ReadValue)
                throw new Rejected("unsupported");
            string role = (operation == Operation.Invoke ? ControlType.Button : ControlType.Edit).ProgrammaticName;
            Match[] matches = Scan(name).Where(candidate => candidate.Control.Role == role).ToArray();
            if (matches.Length != 1)
                throw new Rejected(matches.Length == 0 ? "not-found" : "ambiguous-control");
            return matches[0];
        }

        private List<Match> Scan(string name)
        {
            CheckWindow();
            var matches = new List<Match>();
            var pending = new Stack<KeyValuePair<AutomationElement, int>>();
            TreeWalker walker = TreeWalker.RawViewWalker;
            AutomationElement first = walker.GetFirstChild(Root());
            if (first != null)
                pending.Push(new KeyValuePair<AutomationElement, int>(first, 1));
            int visited = 0;
            while (pending.Count != 0)
            {
                CheckLive();
                var item = pending.Pop();
                if (++visited > MaxElements || item.Value > MaxDepth)
                    throw new Rejected("tree-limit");
                AutomationElement element = item.Key;
                AutomationElement child = null;
                if (element.Current.ProcessId == pid)
                {
                    IntPtr handle = new IntPtr(element.Current.NativeWindowHandle);
                    if ((handle == IntPtr.Zero || handle == window ||
                        (Native.IsChild(window, handle) && Native.OwnerPid(handle) == pid)) &&
                        !element.Current.IsPassword)
                    {
                        Match match = Describe(element, name);
                        if (match != null)
                            matches.Add(match);
                        child = walker.GetFirstChild(element);
                    }
                }
                AutomationElement next = walker.GetNextSibling(element);
                if (next != null)
                    pending.Push(new KeyValuePair<AutomationElement, int>(next, item.Value));
                if (child != null)
                    pending.Push(new KeyValuePair<AutomationElement, int>(child, item.Value + 1));
            }
            CheckWindow();
            return matches;
        }

        private Match Describe(AutomationElement element, string name)
        {
            if (!element.Current.IsControlElement)
                return null;
            string label = element.Current.Name;
            if (String.IsNullOrWhiteSpace(label) || Encoding.UTF8.GetByteCount(label) > 96 ||
                label.Any(Char.IsControl) ||
                (name != null && !String.Equals(label, name, StringComparison.Ordinal)))
                return null;
            var type = element.Current.ControlType;
            // Retain same-role matches even when the provider lacks the requested pattern.
            object invoke = null;
            object value = null;
            if (type == ControlType.Button)
                element.TryGetCurrentPattern(InvokePattern.Pattern, out invoke);
            if (type == ControlType.Edit)
                element.TryGetCurrentPattern(ValuePattern.Pattern, out value);
            if (name == null && invoke == null && value == null)
                return null;
            var pattern = (ValuePattern)value;
            return new Match
            {
                Element = element,
                Control = new Control(label, type.ProgrammaticName,
                    element.Current.IsEnabled && !element.Current.IsOffscreen,
                    invoke != null, value != null,
                    mode == Mode.Foreground && pattern != null && !pattern.Current.IsReadOnly),
                Invoke = (InvokePattern)invoke,
                Value = pattern
            };
        }

        private void CheckLive()
        {
            if (Thread.CurrentThread.ManagedThreadId != threadId)
                throw new Rejected("wrong-client-thread");
            if (Volatile.Read(ref stopped) != 0)
                throw new Rejected("stopped");
        }

        private void CheckProcess()
        {
            try
            {
                using (var process = Process.GetProcessById(pid))
                {
                    if (process.HasExited || process.StartTime.ToUniversalTime().Ticks != started)
                        throw new Rejected("process-stale");
                }
            }
            catch (ArgumentException)
            {
                throw new Rejected("process-stale");
            }
        }

        private AutomationElement Root()
        {
            var root = AutomationElement.FromHandle(window);
            if (root == null || root.Current.ProcessId != pid ||
                new IntPtr(root.Current.NativeWindowHandle) != window ||
                !root.Current.IsEnabled || root.Current.IsOffscreen || root.Current.IsPassword)
                throw new Rejected("window-stale");
            return root;
        }

        private void CheckWindow()
        {
            CheckLive();
            CheckProcess();
            if (Native.UniqueWindow(pid, title) != window || !Root().GetRuntimeId().SequenceEqual(rootId))
                throw new Rejected("window-stale");
            CheckLive();
        }
    }

    public static class Native
    {
        private delegate bool WindowCallback(IntPtr handle, IntPtr data);

        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool EnumWindows(WindowCallback callback, IntPtr data);
        [DllImport("user32.dll")]
        private static extern uint GetWindowThreadProcessId(IntPtr handle, out uint processId);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        private static extern int GetWindowText(IntPtr handle, StringBuilder caption, int capacity);
        [DllImport("user32.dll")]
        private static extern bool IsWindowVisible(IntPtr handle);
        [DllImport("user32.dll")]
        private static extern bool IsWindowEnabled(IntPtr handle);
        [DllImport("user32.dll")]
        private static extern IntPtr GetWindow(IntPtr handle, uint command);
        [DllImport("user32.dll")]
        internal static extern bool IsChild(IntPtr parent, IntPtr child);
        [DllImport("user32.dll")]
        private static extern IntPtr GetForegroundWindow();
        [DllImport("user32.dll")]
        private static extern bool GetCursorPos(out Point point);

        [StructLayout(LayoutKind.Sequential)]
        private struct Point
        {
            public int X;
            public int Y;
        }

        internal static int OwnerPid(IntPtr handle)
        {
            uint pid;
            return GetWindowThreadProcessId(handle, out pid) == 0 ? 0 : (int)pid;
        }

        internal static IntPtr Foreground()
        {
            return GetForegroundWindow();
        }

        // Opaque comparison values for the smoke test. Reports omit these values.
        public static long[] DesktopSample()
        {
            Point point;
            IntPtr foreground = Foreground();
            if (foreground == IntPtr.Zero || !GetCursorPos(out point))
                throw new Rejected("desktop-unavailable");
            return new[] { foreground.ToInt64(), (long)point.X, (long)point.Y };
        }

        internal static IntPtr UniqueWindow(int pid, string title)
        {
            var matches = new List<IntPtr>();
            bool enumerated = EnumWindows((handle, data) =>
            {
                if (OwnerPid(handle) != pid || !IsWindowVisible(handle))
                    return true;
                var caption = new StringBuilder(title.Length + 2);
                GetWindowText(handle, caption, caption.Capacity);
                if (String.Equals(caption.ToString(), title, StringComparison.Ordinal))
                    matches.Add(handle);
                return true;
            }, IntPtr.Zero);
            if (!enumerated)
                throw new Rejected("window-enumeration-failed");
            if (matches.Count != 1)
                throw new Rejected(matches.Count == 0 ? "window-not-found" : "ambiguous-window");
            IntPtr match = matches[0];
            if (!IsWindowEnabled(match))
                throw new Rejected("window-disabled");
            // WinForms can use a hidden same-process owner to suppress a taskbar entry.
            IntPtr owner = GetWindow(match, 4); // GW_OWNER
            if (owner != IntPtr.Zero && (OwnerPid(owner) != pid || IsWindowVisible(owner)))
                throw new Rejected("window-owner-out-of-scope");
            return match;
        }
    }
}
