# Glide alpha.2 test results

December 15, 2026. These are CPU tests in one Linux environment and on one Windows laptop. The browser cases use bundled local apps in disposable profiles. No personal documents, account data or microphone samples are included in these reports. Test counts describe these cases only.

## Application results

| Experiment | Linux | Windows | What passed |
| --- | --- | --- | --- |
| [18 authored requests](../../eval/preview_requests.json) | [18/18](probes-linux.json) | [18/18](probes-windows.json) | 12 accepted workflows, 17 verified operations and 6 correct refusals per host |
| One-page PDF | [Pass](pdf-linux.json) | [Pass](pdf-windows.json) | No file before approval, then one PDF with independently extracted accented text |
| Live lab | [4/4](live-linux.json) | [4/4](live-windows.json) | Notes, Files, an actual browser download and a Directory form. A changed review and Stop both prevented dispatch |
| Offscreen directory | [7/7](scroll-linux.json) | [7/7](scroll-windows.json) | Four unique records, two duplicate names, one absent target. Neither duplicate opened a record |
| Changed-view recovery | [7/7](recovery-linux.txt) | [7/7](recovery-windows.txt) | Bounded retries during preview. Changed approval and replay stay invalid |
| Planner boundary | [21/21](fallback-linux.txt) | [21/21](fallback-windows.txt) | A failed loopback connection fell back to the real pinned GGUF. Refusals and invalid plans still stopped |
| Real model interchange | [21/21](../../providers/interchange.json) | [21/21](interchange-windows.json) | 1.5B → 0.5B → 1.5B on the same local endpoint. Loaded weights checked. Both JSON probes also passed |
| Local planner settings | [Pass](chooser-linux.json) | [Pass](chooser-windows.json) | A synthetic streaming endpoint exercised the real panel and subprocess. Changing alias discarded the plan. No actions ran |
| SDK | [Pass](sdk-linux.json) | [Pass](sdk-windows.json) | Two actions returned with review required. The MCP tool cannot execute them |
| Launcher | [Pass](launcher-linux.json) | [Pass](launcher-windows.json) | Both panels opened with optional voice controls and microphone off |
| Live voice panel | [Pass](lab-voice-linux.txt) | [Pass](lab-voice-windows.txt) | Synthetic WAVs stopped preview and replay before delivery. Approval remained manual |

The [18 requests](../../eval/preview_requests.json) were written with knowledge of the code and frozen before running the models. The six reviewed actions are archive, pin, download, write a DOCX, create an XLSX and export a PDF. The office operations use installed applications. Windows uses Word and WSL Calc. Linux uses Writer and Calc. The browser actions affect synthetic data. The separate 96-case regression matched all known requests and verified 73 operations on each platform. [Linux run](regression-linux.json) · [Windows run](regression-windows.json) See [earlier blind testing and failures](../../eval/README.md).

## Reading controls with a local visual model

The [panel reader](../../live/REVIEW_READER.md) sends the selected button crop to a local CPU model on request. [Linux](reader-linux.json) and [Windows](reader-windows.json) checks verified a match, an intentional mismatched caption, discarded late output after navigation, voice Stop from synthetic speech, worker shutdown and one-use replay. The reader helps a person inspect an annotation. It does not grant permission to click.

The separate [guarded button experiment](../../live/VLM.md) checks actual browser effects. On both platforms, a stale answer, mismatched text, declined review, changed review or Stop produced zero clicks. A fresh match plus approval produced one click. [Linux baseline](vlm-linux.txt) · [Windows baseline](vlm-windows.txt)

| One run with reuse enabled | First read including startup | New Staff crop | Same crop after a fresh review | Whole approved step with automated review |
| --- | ---: | ---: | ---: | ---: |
| [Linux Chromium](vlm-cached-linux.txt) | 6,475 ms | 2,106 ms | 32 ms | 142 ms |
| [Windows Edge](vlm-cached-windows.txt) | 30,250 ms | 4,886 ms | 57 ms | 224 ms |

The running worker retains only the last crop digest and transcription for reuse. The repeat times include the browser freshness check. The first Windows baseline took 50,407 ms. These individual measurements have different workloads and startup costs. They do not establish general response latency or a speed advantage over another product.

## Native scope

- Windows verified [same-title isolation](workflow-windows.json) and [Rust-supervised WPF dispatch](supervisor-windows.json) for two different item orders. Each supervised run submitted three UI Automation invocations, checked a single receipt through UIA and fixture state, and denied wrong identity, stale control, cancellation and replay. Foreground and cursor samples agreed. Movement between samples can go undetected.
- [X11](../../fixture/README.md) uses a private Xvfb server. The separate Stop window stayed outside target capture. A cooperating form received guarded text and wheel events. Takeover events were synthetic.
- [Wayland](../../native/platforms/wayland-headless-linux.json) verified all 57,600 pixels in a headless Sway scene and invalidated old frames after resizing. There is no physical Wayland input qualification.

## Interruption reliability

**Use manual Stop or Escape while the panel has focus.** Live speech remains experimental. A manually started Windows playback check counted a success only if an active synthetic job and playback were interrupted. In the earlier [three-attempt check](../live/voice-windows.json) the second attempt failed. No recording or transcript exists to reconstruct its exact cause.

Subsequent diagnostic trials recorded categories without retaining speech. One “Glide stop” run interrupted 1/3. One rejected command was below confidence and another resembled a different phrase. “Glide cancel” interrupted 2/3 before adding keyword confirmation for Cancel. With confirmation available, the next Cancel run interrupted 0/3. All three exact-command results were below the acceptance threshold, with no capture gaps reported. The small samples cannot separate recognition, playback, room and human variation. The sensitive preference was added after these trials and has only synthetic evidence.

| Filtered test | Commands interrupted | Unintended interruptions |
| --- | ---: | ---: |
| [Baseline Stop challenge](challenge-baseline-linux.txt) | 3/7 | 1/10 |
| Primary recognizer, [Linux](challenge-primary-linux.txt) and [Windows](challenge-primary-windows.txt) | 4/7 each | 1/10 each |
| With keyword confirmation, [Linux](challenge-linux.txt) and [Windows](challenge-windows.txt) | 5/7 each | 1/10 each |
| Sensitive Stop, [Linux](challenge-sensitive-linux.txt) and [Windows](challenge-sensitive-windows.txt) | 6/7 each | 1/10 each |
| [Linux Cancel with verifier](cancel-linux.txt) | 7/12 | 0/48 |
| [Linux sensitive Cancel](cancel-sensitive-linux.txt) | 11/12 | 6/48 |
| [Windows Cancel with verifier](cancel-windows.txt) | 2/3 | 0/12 |
| [Windows sensitive Cancel](cancel-sensitive-windows.txt) | 3/3 | 1/12 |

The false Stop in the challenge followed a 625 ms pause in “Glide stop by the bank.” Sensitive mode can interrupt on “Glide cancelled.” It is opt-in and can only revoke pending work. The easier [Linux](echo-linux.txt) and [Windows](echo-windows.txt) echo tests each recovered 6/6 synthetic commands and rejected 12/12 controls in each of two mixes. They reuse source voices. Results from the different suites should not be pooled.

## Reproduce

Run `python3 eval/audit_next.py` at the repository root to audit recorded results without model downloads. For a fresh run, follow the [language evaluation](../../eval/README.md) with `eval/preview_requests.json` as the input and held-out path, and provide Poppler’s `pdftotext` for PDF checks. Use [Live lab](../../live/README.md), [model interchange](../../providers/README.md), [speech challenge](../../voice/CHALLENGE.md), and [Windows supervision](../../native/WINDOWS_SUPERVISOR.md) for the individual tests. The tests used staged source on Windows. The distributed executable uses a separate Windows GNU cross-build.
