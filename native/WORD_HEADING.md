# Format the title of a fresh draft in Microsoft Word

This operation creates a two-paragraph draft from supplied text, applies Word's built-in **Heading 1** to the title and publishes a new DOCX after independent verification. It accepts a title and body instead of an input file. Preview runs on Python 3 without opening Word or writing files.

```powershell
py -3 native\word_heading.py --title "Project review" --body "The team meets at noon."
```

To apply the preview, use Windows PowerShell 5.1, Python 3.11+ and an installed, closed desktop copy of Microsoft Word. Run from the runtime root. Only `word_heading.py` and `word_heading.ps1` are required and the two files must be adjacent.

```powershell
py -3 native\word_heading.py --apply --title "Project review" --body "The team meets at noon." --output-dir Results
```

Success returns the fresh output path, `"mutations": 1`, and `"independent_docx_readback": true`. The script starts a hidden Word instance, checks its PID and start time, then opens a digest-checked, generated DOCX read-only. It binds the observed paragraph range to the COM document identity, source path, exact text and original outline level. Dispatch consumes a single-use permit. Word applies the style through the bound range. The adapter reads the in-memory WordOpenXML and closes the read-only source without saving it. This avoids a blocking Save As dialog observed on Windows. The host builds a fresh package using only the document and styles XML parts with newly generated relationships. It excludes the source package's document properties. Review sensitive content before sharing.

The host checks that Word has exited and the source digest still matches. It independently verifies both paragraph texts, the heading style definition and the body's outline level before moving the file to its unique destination. [Word range styles](https://learn.microsoft.com/en-us/office/vba/api/word.range.style) · [Word built-in styles](https://learn.microsoft.com/en-us/office/vba/api/word.wdbuiltinstyle)

## Check refusal and replay

Run each probe with Word closed. Stop revokes the observed permit before dispatch. The stale probe closes the observed document and opens a second byte-identical fresh file before presenting the original permit. Both runs save a staging copy for independent inspection and delete it on exit. The checks require two plain paragraphs, zero heading mutations, and a consumed-permit refusal on replay. Pressing Ctrl+C during a run signals cancellation and prevents publication.

```powershell
py -3 native\word_heading.py --check-stop
py -3 native\word_heading.py --check-stale
```

The adapter addresses the document through Word COM. It sends no desktop input and reads no screen pixels. Closing the caller during a synchronous Word operation can take time. If Word automation stalls, the host reports the timeout and leaves the Word process for the operator to inspect.

## Reproduce the local verifier tests

```sh
python3 -m unittest discover -s native -p 'test_word_heading.py'
```

These tests cover preview, XML escaping, title/body boundaries, a changed body or title, wrong paragraph styling, custom styles and extra line breaks. A separate Linux LibreOffice Writer round-trip confirmed that the generated input is a readable two-paragraph DOCX. Microsoft Word behavior requires a Windows run.
