# Rust-supervised WPF workflow qualification

Open the development Windows x64 bundle’s `native` directory, or extract the standalone qualification archive. In that folder on an interactive Windows desktop with Windows PowerShell 5.1 and .NET Framework 4.8, run the following command. Keep the foreground window and pointer steady until the fixture closes.

```powershell
powershell.exe -NoProfile -NonInteractive -Mta -File .\qualify_windows_supervisor.ps1 -Item Quartz
```

The local script starts one non-activating WPF fixture and a Rust controller. The only mutation requests are UI Automation Invoke operations addressing that fixture's **Choose Cobalt**, **Choose Quartz**, and **Confirm item** buttons. The controller holds the app-scope observation tokens and the cancellation handle. The native adapter binds numbered controls to the process start time, window, UI Automation runtime IDs and bounds.

Rust first rejects a deliberately mismatched process generation. It then authorizes two selections and rejects the first selection's replaced confirmation control. It revokes the next confirmation at the Rust dispatch permit, authorizes a fresh confirmation and rejects a replay. Rust checks the fixture's independently written state after each transition and refusal. PowerShell checks the UIA readback, three native calls and the fixture's activation marker. A successful default run prints `"passed": true` and a `Quartz:1` receipt. Pass `-Item Cobalt` for the reverse order.

The foreground handle and cursor position are sampled around dispatch. A transient change that returns between samples can go undetected. The dedicated `commit_sampled` result expresses that limitation. The script removes the temporary fixture, synthetic state and title at exit.

## Rebuild from the runtime root

```sh
RUSTFLAGS="--remap-path-prefix=$HOME=/build -C strip=symbols" cargo build --offline --locked --release -p glide-core --example windows_workflow --target x86_64-pc-windows-gnu
cargo build --offline --locked -p glide-core --example windows_workflow
python3 native/test_windows_supervisor.py
```

For a manual transfer, place `windows_workflow.exe` from the Windows release examples folder alongside `qualify_windows_supervisor.ps1`, `windows_uia.cs`, `windows_uia_no_focus.cs`, `windows_uia_supervisor.cs` and `windows_uia_wpf_workflow_fixture.cs` from the native folder. In a full source checkout you can also supply the executable with `-Supervisor <path>`.
