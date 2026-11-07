"""Start the app and open it in the browser once it is ready. Used by start.bat."""
import socket
import threading
import time
import webbrowser

import uvicorn

PORT = 8000


def open_when_ready():
    while True:
        try:
            socket.create_connection(("127.0.0.1", PORT), timeout=1).close()
            break
        except OSError:
            time.sleep(0.5)
    webbrowser.open(f"http://localhost:{PORT}")


if __name__ == "__main__":
    print("Camp Attendance is starting. Your browser will open by itself.")
    print("Keep this window open while using the app. Close it when you are done.\n")
    threading.Thread(target=open_when_ready, daemon=True).start()
    uvicorn.run("backend.app:app", host="127.0.0.1", port=PORT)
