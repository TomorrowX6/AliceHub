#!/usr/bin/env python3
"""WebGameStore: serve local files, fetch the rest from the server once, verify and update them."""
from pathlib import Path
import http.server, re, subprocess, tempfile, threading, unittest

ROOT = Path(__file__).resolve().parents[2]


class WebGameTests(unittest.TestCase):
    def test_store(self):
        hits = []
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            published = work / "published"
            published.mkdir()

            class Handler(http.server.BaseHTTPRequestHandler):
                def log_message(self, *args): pass

                def reply(self, status, body, headers=()):
                    self.send_response(status)
                    for key, value in headers: self.send_header(key, value)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

                def do_GET(self):
                    if self.path == "/hits": return self.reply(200, "\n".join(hits).encode())
                    path = self.path.removeprefix("/files/") if hasattr(str, "removeprefix") else self.path[len("/files/"):]
                    if self.headers.get("Authorization") != "Bearer t": return self.reply(401, b"")
                    source = published / path
                    if not source.is_file(): return self.reply(404, b"")
                    data, wanted = source.read_bytes(), re.fullmatch(r"bytes=(\d+)-(\d+)", self.headers.get("Range") or "")
                    hits.append(path + (f" {wanted[1]}-{wanted[2]}" if wanted else ""))
                    if not wanted: return self.reply(200, data)
                    start, end = int(wanted[1]), int(wanted[2])
                    self.reply(206, data[start:end + 1], [("Content-Range", f"bytes {start}-{end}/{len(data)}")])

            binary = work / "checks"
            subprocess.run(["xcrun", "swiftc", "-swift-version", "5", str(ROOT / "ios/App/WebGame.swift"),
                            "-parse-as-library", str(ROOT / "ios/Tests/WebGameChecks.swift"), "-o", str(binary)], check=True)
            server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                subprocess.run([str(binary), f"http://127.0.0.1:{server.server_port}", str(published)], check=True, timeout=60)
            finally:
                server.shutdown()


if __name__ == "__main__":
    unittest.main()
