using System;
using System.Collections.Generic;
using System.Linq;
using System.Windows;
using System.Windows.Automation;

namespace Glide.NativeUiAutomation
{
    // Compiled only by the workflow qualification. Each mapping lives within
    // one process/start time/HWND/root runtime ID binding established by Open.
    public sealed partial class Session
    {
        private sealed class FixtureBinding
        {
            internal long Id;
            internal Selection Selection;
            internal Rect Bounds;
        }

        private Dictionary<string, FixtureBinding> fixtureButtons =
            new Dictionary<string, FixtureBinding>(StringComparer.Ordinal);
        private long nextId;

        public long[] FixtureIdentity()
        {
            CheckWindow();
            return new long[] { pid, started, window.ToInt64() };
        }

        public object[] FixtureButtons()
        {
            var fresh = new Dictionary<string, FixtureBinding>(StringComparer.Ordinal);
            var rows = new List<object>();
            foreach (string name in new[] { "Choose Cobalt", "Choose Quartz", "Confirm item" })
            {
                Match match;
                try { match = Unique(name, Operation.Invoke); }
                catch (Rejected error)
                {
                    if (name == "Confirm item" && error.Code == "not-found")
                        continue;
                    throw;
                }
                var selection = new Selection(this, Operation.Invoke, match.Control,
                    match.Element, System.Diagnostics.Stopwatch.GetTimestamp());
                FixtureBinding previous;
                long id = fixtureButtons.TryGetValue(name, out previous) &&
                    previous.Selection.Handle == selection.Handle &&
                    previous.Selection.RuntimeId.SequenceEqual(selection.RuntimeId)
                    ? previous.Id : checked(++nextId);
                Rect bounds = match.Element.Current.BoundingRectangle;
                var binding = new FixtureBinding { Id = id, Bounds = bounds, Selection = selection };
                fresh.Add(name, binding);
                rows.Add(new { id = id, name = name,
                    enabled = match.Control.Enabled && match.Control.CanInvoke,
                    x = checked((int)Math.Floor(bounds.X)), y = checked((int)Math.Floor(bounds.Y)),
                    width = checked((ushort)Math.Ceiling(bounds.Width)),
                    height = checked((ushort)Math.Ceiling(bounds.Height)) });
            }
            fixtureButtons = fresh;
            return rows.ToArray();
        }

        public void InvokeFixtureButton(long id)
        {
            FixtureBinding binding = fixtureButtons.Values.SingleOrDefault(item => item.Id == id);
            if (binding == null)
                throw new Rejected("stale-control");
            var current = Current(binding.Selection);
            if (current.Element.Current.BoundingRectangle != binding.Bounds)
                throw new Rejected("stale-control");
            Invoke(binding.Selection);
        }
    }
}
