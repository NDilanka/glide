# Foreground LibreOffice Writer on a private Linux display

Run from the repository root on Debian or Ubuntu with Python 3.11+, LibreOffice Writer, Xvfb, libX11 and libXtst installed. This uses the distribution Writer binary at `/usr/lib/libreoffice/program/soffice.bin` and shares the Xlib bindings in `native/qualify_x11.py`.

```sh
python3 -B native/writer_x11/workflow.py --text "Reviewed draft"
```

Review the terminal preview and enter `RUN`. Glide creates a new ODT containing “Unreviewed draft”, opens it in Writer, selects the text with Ctrl+A, types the replacement, and saves with Ctrl+S. The terminal prints the paragraph read from the saved ODT. Ctrl+C stops queued keys. Use `--pace-ms 100` to slow the operation. Supported text contains up to 100 ASCII letters, digits and single spaces with an optional final period.

Each run creates a private temporary home, Writer profile, ODT and Xauthority cookie. Xvfb allocates its own display number and listens on Unix sockets with TCP disabled. The adapter checks the socket peer UID and PID against the Xvfb child. Writer receives a fresh environment and receives focus during setup. The runner accepts no existing document or display argument. The virtual display and temporary files are discarded when the run exits.

The single-use approval binds the replacement text and the generated file’s device, inode, size and modification time. Before each complete chord, the supervisor checks Stop, the private server and Writer process, the window’s PID and document title, pending focus-loss events, current input focus and file identity. It briefly grabs the private X server while checking and sending the press/release pair. Focus loss revokes the review even if focus returns. A Stop between chords leaves delivered characters in the temporary Writer buffer. Stop latency can include the chord already being delivered.

## Reproduce qualification

```sh
python3 -B -m unittest discover -s native/writer_x11
python3 -B native/writer_x11/workflow.py --verify
```

The qualification sends XTEST keyboard events to the foreground Writer window and reads the saved ODT's XML through an independent ZIP reader. It checks a complete edit, focus loss and return, Stop before dispatch, Stop during typing, replay, a changed file and an exited Writer process. The mid-run trial checks the prior save remains intact, obtains a fresh save-only review, then verifies the actual remaining text. The receipt covers LibreOffice on Xvfb. Physical desktop focus, Wayland and physical input interruption require separate qualification.
