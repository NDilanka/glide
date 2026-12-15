# Saved instructions

Use **Saved drafts** in the reviewed workflows panel to give the current instruction a name and save its exact text. Open a saved draft to inspect it or choose **Load into editor**. Loading changes the editable instruction. Choose **Plan**, review the new proposal, and approve it separately when you're ready.

Glide saves text only when you choose **Save current instruction**. The dialog shows the local plaintext database path. By default it is `%LOCALAPPDATA%\Glide\saved-drafts.sqlite3` on Windows and `$XDG_DATA_HOME/glide/saved-drafts.sqlite3` on Linux, with `~/.local/share/glide/saved-drafts.sqlite3` as the Linux fallback. Other software with access to your local files can read unencrypted drafts. The database holds draft names and instruction text.

Choose **Delete draft** to remove one named draft or **Reset saved drafts** to remove every draft in the store. Glide asks for confirmation before removing a draft or replacing one with the same name.
