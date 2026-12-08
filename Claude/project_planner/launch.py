"""Start Project Planner: the local server on http://127.0.0.1:5050, the free OmniAI engine if it is
installed but stopped, and a browser window. Double-click "Project Planner" on the Desktop to run this.

If the planner is already running, this just opens the browser on it.
"""
import os
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
URL = "http://127.0.0.1:5050"

BROWSERS = [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe")]


def running() -> bool:
    try:
        with urllib.request.urlopen(URL + "/api/meta", timeout=2) as r:
            return r.status == 200
    except Exception:
        return False


def open_window():
    for b in BROWSERS:
        if os.path.isfile(b):   # its own app-style window, like OmniAI
            subprocess.Popen([b, f"--app={URL}", "--window-size=1500,950"])
            return
    webbrowser.open(URL)


def main():
    sys.path.insert(0, HERE)
    os.chdir(HERE)
    if running():
        open_window()
        return
    import ai
    threading.Thread(target=ai.ensure_free, daemon=True).start()   # free AI fallback, in the background

    def opener():
        for _ in range(60):
            if running():
                open_window()
                return
            time.sleep(0.5)
    threading.Thread(target=opener, daemon=True).start()
    import socket
    for _ in range(20):         # a just-closed copy may still hold the port for a moment
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", 5050)) != 0:
                break
        if running():
            return
        time.sleep(0.5)
    import app
    app.app.run(host="127.0.0.1", port=5050, debug=False, use_reloader=False, threaded=True)


if __name__ == "__main__":
    main()
