# WPF background item workflow

Run from the runtime directory in Windows PowerShell 5.1 on an interactive Windows desktop. Keep the foreground window and pointer steady until the command exits.

```powershell
powershell.exe -NoProfile -NonInteractive -Mta -File native\qualify_windows_workflow.ps1 -Item Quartz
```

The command starts two disposable WPF processes with identical titles and controls. It uses UI Automation button invocations to choose an item and confirm it. The fixture exposes the selection and receipt through read-only UI Automation controls and independently publishes both values to a temporary file.

The probe selects Cobalt, holds its confirmation selection, and chooses Quartz. The replacement **Confirm item** button has the same accessible name, so the adapter must reject the old selection by runtime identity. A fresh confirmation must yield `Quartz:1`. The probe then selects Cobalt again, stops the session with confirmation pending, and verifies that the receipt still reads `Quartz:1`. A selection presented to the other same-title process must be refused, and that process must retain its original state throughout. Pass `-Item Cobalt` to reverse the roles of the two items.

The run checks fixture activation events and foreground and cursor samples, and the adapter samples around each dispatch. The JSON contains synthetic fixture values and check outcomes. The command closes both fixture processes and removes its temporary directory. Qualification covers this WPF fixture and UI Automation Invoke buttons on the tested desktop.
