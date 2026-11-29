# Tests

Run these from the project folder. None of them press real keys, move the real mouse,
change the real volume, or write to your real `config.json`.

| Script | What it does |
|---|---|
| `python tests/test_remote.py` | The main automated suite (server, PIN, sleep rules, Shorts auto-scroll, volume slider). Ends with `ALL PASS` or `SOME FAILED`. |
| `python tests/preview_remote.py` | Serves the phone page at http://127.0.0.1:8799/#pin=123456 so you can try the UI in a browser. Everything it would do on the PC is only printed. Stop it with Ctrl+C. |
| `python tests/test_tray.py` | Opens the tray app's QR window and saves a screenshot. |
| `python tests/test_overlay.py` | Shows the "Still watching?" and black overlays in a small window on the ultrawide and saves screenshots. |
| `python tests/test_counter.py` | Shows the Shorts countdown number and "Going to sleep" and saves screenshots. |

The three screenshot scripts briefly put windows on your screen and print the folder the
screenshots went to. The tray, overlay and counter scripts need the tray libraries
(`python -m pip install --user -r requirements.txt`).
