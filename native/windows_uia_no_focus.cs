using System;
using System.Linq;
using System.Runtime.InteropServices;

namespace Glide.NativeUiAutomation
{
    // Minimal UIAutomationCore COM ABI from the Windows SDK UIAutomationClient.idl.
    // The managed Windows Automation wrapper does not expose AutoSetFocus.
    internal sealed class BackgroundInvocation : IDisposable
    {
        private static readonly Guid ClassId = new Guid("e22ad333-b25f-460c-83d0-0581107395c9");
        private static readonly Guid ClientId = new Guid("34723aff-0c9d-49d0-9896-7ab52df8cd8a");
        private static readonly Guid InvokeId = new Guid("fb377fbe-8ea6-46d5-9c73-6499642d3059");

        private readonly ComReference client;
        private readonly ComReference pattern;

        private BackgroundInvocation(ComReference client, ComReference pattern)
        {
            this.client = client;
            this.pattern = pattern;
        }

        internal static BackgroundInvocation Prepare(IntPtr targetWindow, int pid, string name, int[] runtimeId)
        {
            Guid classId = ClassId;
            Guid clientId = ClientId;
            IntPtr pointer;
            Marshal.ThrowExceptionForHR(CoCreateInstance(ref classId, IntPtr.Zero, 1, ref clientId, out pointer));
            var client = new ComReference(pointer);
            try
            {
                Marshal.ThrowExceptionForHR(client.Method<SetInt>(59)(client.Pointer, 0)); // put_AutoSetFocus
                if (ReadInt(client, 58) != 0) // get_AutoSetFocus
                    throw new Rejected("uia-auto-focus-enabled");
                Marshal.ThrowExceptionForHR(client.Method<SetInt>(61)(client.Pointer, 3000)); // put_ConnectionTimeout
                Marshal.ThrowExceptionForHR(client.Method<SetInt>(63)(client.Pointer, 3000)); // put_TransactionTimeout
                Marshal.ThrowExceptionForHR(client.Method<FromHandle>(6)(client.Pointer, targetWindow, out pointer));
                using (var root = new ComReference(pointer))
                using (var samePid = PropertyCondition(client, 30002, pid)) // UIA_ProcessIdPropertyId
                using (var sameName = PropertyCondition(client, 30005, name)) // UIA_NamePropertyId
                {
                    if (ReadInt(root, 20) != pid) // CurrentProcessId
                        throw new Rejected("uia-native-window-mismatch");
                    Marshal.ThrowExceptionForHR(client.Method<Combine>(25)(
                        client.Pointer, samePid.Pointer, sameName.Pointer, out pointer));
                    using (var condition = new ComReference(pointer))
                    {
                        Marshal.ThrowExceptionForHR(root.Method<FindAll>(6)(
                            root.Pointer, 4, condition.Pointer, out pointer)); // TreeScope_Descendants
                        using (var matching = new ComReference(pointer))
                        {
                            int count = ReadInt(matching, 3);
                            if (count > 512)
                                throw new Rejected("tree-limit");
                            ComReference invoke = null;
                            try
                            {
                                for (int i = 0; i < count; i++)
                                {
                                    Marshal.ThrowExceptionForHR(matching.Method<Index>(4)(matching.Pointer, i, out pointer));
                                    using (var candidate = new ComReference(pointer))
                                    {
                                        if (ReadInt(candidate, 21) != 50000) // UIA_ButtonControlTypeId
                                            continue;
                                        if (invoke != null)
                                            throw new Rejected("ambiguous-control");
                                        int[] actual;
                                        Marshal.ThrowExceptionForHR(candidate.Method<RuntimeId>(4)(candidate.Pointer, out actual));
                                        if (actual == null || !actual.SequenceEqual(runtimeId) ||
                                            ReadInt(candidate, 28) == 0 || ReadInt(candidate, 35) != 0 ||
                                            ReadInt(candidate, 38) != 0) // CurrentIsEnabled/Password/Offscreen
                                            throw new Rejected("uia-native-control-mismatch");
                                        Guid invokeId = InvokeId;
                                        Marshal.ThrowExceptionForHR(candidate.Method<PatternAs>(14)(
                                            candidate.Pointer, 10000, ref invokeId, out pointer)); // UIA_InvokePatternId
                                        invoke = new ComReference(pointer);
                                    }
                                }
                                if (invoke == null)
                                    throw new Rejected("uia-native-control-not-found");
                                return new BackgroundInvocation(client, invoke);
                            }
                            catch
                            {
                                if (invoke != null)
                                    invoke.Dispose();
                                throw;
                            }
                        }
                    }
                }
            }
            catch
            {
                client.Dispose();
                throw;
            }
        }

        internal void Invoke()
        {
            Marshal.ThrowExceptionForHR(pattern.Method<InvokeNoArgs>(3)(pattern.Pointer));
        }

        public void Dispose()
        {
            pattern.Dispose();
            client.Dispose();
        }

        private static int ReadInt(ComReference target, int slot)
        {
            int value;
            Marshal.ThrowExceptionForHR(target.Method<GetInt>(slot)(target.Pointer, out value));
            return value;
        }

        private static ComReference PropertyCondition(ComReference client, int id, object value)
        {
            IntPtr pointer;
            Marshal.ThrowExceptionForHR(client.Method<Condition>(23)(client.Pointer, id, value, out pointer));
            return new ComReference(pointer);
        }

        private sealed class ComReference : IDisposable
        {
            internal IntPtr Pointer { get; private set; }

            internal ComReference(IntPtr pointer)
            {
                if (pointer == IntPtr.Zero)
                    throw new Rejected("uia-com-interface-unavailable");
                Pointer = pointer;
            }

            internal T Method<T>(int slot) where T : class
            {
                IntPtr vtable = Marshal.ReadIntPtr(Pointer);
                IntPtr address = Marshal.ReadIntPtr(vtable, slot * IntPtr.Size);
                return (T)(object)Marshal.GetDelegateForFunctionPointer(address, typeof(T));
            }

            public void Dispose()
            {
                if (Pointer != IntPtr.Zero)
                {
                    Marshal.Release(Pointer);
                    Pointer = IntPtr.Zero;
                }
            }
        }

        [DllImport("ole32.dll")]
        private static extern int CoCreateInstance(ref Guid classId,
            IntPtr outer, uint context, ref Guid interfaceId, out IntPtr result);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        private delegate int GetInt(IntPtr self, out int value);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        private delegate int SetInt(IntPtr self, int value);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        private delegate int FromHandle(IntPtr self, IntPtr handle, out IntPtr element);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        private delegate int Condition(IntPtr self, int propertyId, [MarshalAs(UnmanagedType.Struct)] object value, out IntPtr condition);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        private delegate int Combine(IntPtr self, IntPtr first, IntPtr second, out IntPtr condition);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        private delegate int FindAll(IntPtr self, int scope, IntPtr condition, out IntPtr elements);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        private delegate int Index(IntPtr self, int index, out IntPtr element);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        private delegate int RuntimeId(IntPtr self, [MarshalAs(UnmanagedType.SafeArray, SafeArraySubType = VarEnum.VT_I4)] out int[] id);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        private delegate int PatternAs(IntPtr self, int patternId, ref Guid interfaceId, out IntPtr pattern);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        private delegate int InvokeNoArgs(IntPtr self);
    }
}
