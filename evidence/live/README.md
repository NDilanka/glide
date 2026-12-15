# Development measurements

These checks cover the development source after alpha.1. All local model runs used CPUs. The speech and Windows accessibility checks are separate from the desktop lab. No matched Skydive benchmark has been run.

## What passed

| Test | Evidence | Scope |
| --- | --- | --- |
| Screen-driven workflows | [Linux](linux.json) and [Windows](windows.json) | Four tasks on each host. The original Desktop used ten OCR checks across three tasks. The new Directory task used control labels, quoted text, a drop-down selection and independent local-storage verification. A deliberate pixel change during inference invalidated the old answer. |
| New app on first exposure | [Linux](first-linux.json) and [Windows](first-windows.json) | Two of three outcomes matched, including one reviewer refusal. The model went to telescope inventory when asked for an event time. Review prevented that click. |
| Same app after adding lookahead | [Linux](branches-linux.json) and [Windows](branches-windows.json) | All three known outcomes matched. On both systems two model decisions and eight simulated branches led to the correct event time. The reviewer still had to decline the ambiguous request. |
| Local and streaming HTTP | [Linux](loopback-linux.json) and [Windows](loopback-windows.json) | A real GGUF served on loopback and direct inference agreed on one plan and one constrained JSON step. This checks transport and validation. It gives no accuracy estimate for hosted models. |
| Windows background button | [WPF](wpf.json) and [WinForms](winforms.json) | WPF invocation changed the intended fixture only. The managed client and an earlier WinForms attempt activated the target. WinForms background actions are now refused before dispatch. Both final checks saw stable focus and pointer samples and no fixture activation events. |
| Windows foreground edit | [Readback](foreground.json) | After local approval, Windows UI Automation and a fixture-owned state file confirmed the exact text. An earlier run observed pointer movement and stopped. |
| Windows physical takeover | [Mouse trial](takeover.json) | Movement inside the focused consent window revoked a pending button selection. Both readbacks confirmed no effect. This does not establish a system-wide emergency stop. |

The transfer scorer uses an external reviewer with the expected actions. Ambiguous cases therefore measure enforcement of a refusal, even when the model proposes a step. The lab does not expose the expected sequence or ledger to inference. See [the protocol](../../live/TRANSFER.md). The reports describe experiments during development. Windows workflow reports preceded the additional paint stabilization check used for the final live panel. The panel test passed after that change on both systems.

## Speech reliability

The Linux experiment used two synthetic voices. Each run mixed three simulated echo paths per voice. Negative controls included similar phrases and playback of the command with no user speech.

| Run | Stops detected without filtering | With filtering | False Stops without filtering | With filtering |
| --- | --- | --- | --- | --- |
| [Initial filter](echo-first.txt) | 0/6 | 3/6 | 3/12 | 0/12 |
| [Updated filter, same cases](echo-linux.txt) | 0/6 | 6/6 | 3/12 | 0/12 |
| [Updated filter, alternate delays and more noise](echo-stress-linux.txt) | 0/6 | 4/6 | 2/12 | 0/12 |

The first two runs used the recordings and settings used to tune the filter. The third reused those voices at different delays and gains with a later reflection and new noise. Both misses were on the same synthetic voice. The [Windows synthetic runs](echo-windows.txt) of the updated filter matched both Linux reports, including each false activation and miss.

### Attended Windows interruption

The [completed three-trial check](voice-windows.json) on the updated filter registered **2 of 3** first attempts during active playback. The participant confirmed a single utterance on green in each trial. The synthetic task and playback stopped in trials 1 and 3. Trial 2 missed. The check correctly returned a failing exit status because all three trials must succeed. Keep manual Stop available.

The two successes took 2.853 and 3.353 seconds from the visual cue to receipt. Those times include human reaction, speech and recognition. They cannot measure recognition latency alone. All trials used the same microphone setup, local Vosk catalog grammar and −14 dB playback setting. With only three attempts and no paired hardware baseline, the test gives no estimate of the filter's causal effect. We retained counts and timing only. The cause of the miss is unknown.

Earlier development checks recognized a draft and interrupted playback on a second attempt after a miss. Another registered Stop after playback ended. Two timeouts had uncertain timing. A separate run before the update lost its connection after one unsuccessful trial. We excluded that incomplete run from the three-trial result.

## Reproduction

- [Live lab commands](../../live/README.md) cover the four workflows, screenshots, edit invalidation, Stop and one-use replay.
- [Transfer experiment](../../live/TRANSFER.md) runs the frozen observatory requests.
- [Speech checks](../../voice/README.md) include the offline comparison and optional attended checks.
- [Windows qualification](../../native/README.md) uses only disposable test windows.
- [Model smoke test](../../language/PROVIDERS.md) starts and closes its own loopback server.

Run `python eval/audit_live.py` to check the archived reports for consistent scoring, transfer source hashes, expected effects and review outcomes. This command does not run a browser or repeat a physical test.
