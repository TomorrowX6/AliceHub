#!/usr/bin/env python3
"""EbookSaveSync: two-way save sync with the ebook server, on temporary folders only.

Runs against a small stand-in server. Set EBOOK_SERVER_REPO to an ebook_server checkout (and run this
with a Python that has its requirements) to run the same scenarios against the real server.
"""
from pathlib import Path
import hashlib, http.server, json, os, shutil, subprocess, sys, tempfile, threading, time, unicodedata, unittest
from urllib.parse import quote, unquote

ROOT = Path(__file__).resolve().parents[2]
REAL = os.environ.get("EBOOK_SERVER_REPO")
GAME = "ゲーム & テスト"
sha = lambda data: hashlib.sha256(data).hexdigest()


class StandIn:
    """The part of ebookserver/game_saves.py that the app relies on."""

    def __init__(self, work):
        self.saves, self.running, self.before_put, self.down_after = work / "pc", False, None, None
        self.saves.mkdir()
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args): pass

            def reply(self, status, body):
                body = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def target(self):
                key = unquote(self.path.split("/saves/", 1)[1])
                # Windows treats composed and decomposed names as different files
                assert unicodedata.is_normalized("NFC", key), "decomposed name in the request"
                return outer.saves / key

            def do_GET(self):
                if self.headers.get("Authorization") != "Bearer t": return self.reply(401, {"error": "login"})
                if self.path.endswith("/saves.json"):
                    files = [{"path": p.relative_to(outer.saves).as_posix(), "size": p.stat().st_size, "modified": p.stat().st_mtime,
                              "sha256": sha(p.read_bytes())} for p in sorted(outer.saves.rglob("*")) if p.is_file()]
                    files = [f for f in files if f["path"] != "Volume.sav"]
                    return self.reply(200, {"location": "pc", "running": outer.running, "only": None, "exclude": ["volume.sav", "backup/"], "files": files})
                if outer.down_after is not None:
                    outer.down_after -= 1
                    if outer.down_after < 0: return self.reply(503, {"error": "down"})
                self.reply(200, self.target().read_bytes())

            def do_PUT(self):
                data = self.rfile.read(int(self.headers["Content-Length"]))
                if outer.before_put: outer.before_put()
                target, match = self.target(), self.headers.get("If-Match")
                now = sha(target.read_bytes()) if target.exists() else None
                assert (match is None) == (self.headers.get("If-None-Match") == "*") and self.headers["X-Content-SHA256"] == sha(data)
                if now != (match.strip('"') if match else None): return self.reply(412, {"sha256": now})
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
                self.reply(200, {"written": True})

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)

    def set_running(self, value): self.running = value


class Real:
    def __init__(self, work):
        sys.path.insert(0, REAL)
        from werkzeug.serving import make_server
        from ebookserver.app import create_app
        from ebookserver.config import load_settings
        self.game = work / "games" / GAME
        self.game.mkdir(parents=True)
        (self.game / "AliceStart.ini").write_text(f'GameName = "{GAME}"\nSaveFolder = "SaveData"\n', encoding="utf-8")
        self.saves = work / "documents" / GAME / "SaveData"
        self.saves.mkdir(parents=True)
        (self.saves / "Volume.sav").write_bytes(b"pc volume")
        config = work / "config.json"
        config.write_text(json.dumps({"profiles": {"home": {"libraries": {"books": str(work / "games")}}}, "defaultProfile": "home", "gameLibraries": {"shelf": str(work / "games")}, "gameSaveRoots": [str(work / "documents")],
                                      "gameSaveSync": ["shelf/" + GAME], "cacheRoot": str(work / "cache"), "dataRoot": str(work / "data")}), encoding="utf-8")
        app = create_app(load_settings(config), capture_logs=False)
        self.service = app.extensions["ebookserver"].game_saves
        self.server = make_server("127.0.0.1", 0, app, threaded=True)

    def set_running(self, value):
        self.service.programs = lambda: [str(self.game / "game.exe")] if value else []


class EbookSaveSyncTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory()
        cls.binary = Path(cls.build.name) / "checks"
        subprocess.run(["xcrun", "swiftc", "-swift-version", "5", str(ROOT / "ios/App/EbookSaveSync.swift"), "-parse-as-library",
                        str(ROOT / "ios/Tests/EbookSaveSyncChecks.swift"), "-o", str(cls.binary)], check=True)

    @classmethod
    def tearDownClass(cls): cls.build.cleanup()

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.work = Path(directory.name)
        self.remote = (Real if REAL else StandIn)(self.work)
        self.pc, self.ipad, self.marker = self.remote.saves, self.work / "ipad", self.work / "backups"
        self.ipad.mkdir()
        server = self.remote.server
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        self.base = f"http://127.0.0.1:{server.server_port}/api/games/shelf/{quote(GAME)}"

    def sync(self, mode="twoWay", prefer="none", *extra):
        return subprocess.run([str(self.binary), self.base, str(self.ipad), str(self.work / "state.json"), mode, prefer, str(self.marker), *extra],
                              check=True, capture_output=True, text=True, timeout=30).stdout.strip()

    def files(self, root):
        return {unicodedata.normalize("NFC", p.relative_to(root).as_posix()): p.read_bytes() for p in root.rglob("*") if p.is_file() and p.name != "Volume.sav"}

    def backups(self): return len(self.marker.read_text()) if self.marker.exists() else 0

    def start(self):
        (self.pc / "1.asd").write_bytes(b"one")
        (self.pc / "User").mkdir()
        (self.pc / "User" / "顔が.png").write_bytes(b"face")
        os.utime(self.pc / "1.asd", (1700000000, 1700000000))
        self.assertEqual(self.sync(), "2 0 0 0 -")
        self.assertEqual(self.files(self.ipad), self.files(self.pc))
        self.assertEqual(int((self.ipad / "1.asd").stat().st_mtime), 1700000000)
        self.assertEqual(self.backups(), 0)  # nothing was overwritten

    def test_changes_travel_both_ways(self):
        self.start()
        self.assertEqual(self.sync(), "0 0 0 0 -")
        (self.ipad / "1.asd").write_bytes(b"ipad")
        (self.ipad / "メモが.asd").write_bytes(b"new on ipad")
        for name in ("Volume.sav", "1.asd.bak", ".hidden"): (self.ipad / name).write_bytes(b"local only")
        (self.ipad / "Backup").mkdir()
        (self.ipad / "Backup" / "x.asd").write_bytes(b"local only")
        self.assertEqual(self.sync("uploadOnly"), "0 2 0 0 -")
        self.assertEqual(self.files(self.pc), {"1.asd": b"ipad", "メモが.asd": b"new on ipad", "User/顔が.png": b"face"})
        (self.pc / "1.asd").write_bytes(b"pc again")
        self.assertEqual(self.sync("uploadOnly"), "0 0 0 0 -")
        self.assertEqual((self.ipad / "1.asd").read_bytes(), b"ipad")  # uploads never pull
        self.assertEqual(self.sync(), "1 0 0 0 -")
        self.assertEqual((self.ipad / "1.asd").read_bytes(), b"pc again")
        self.assertEqual(self.backups(), 1)

    def test_conflicts_wait_for_a_choice(self):
        self.start()
        for prefer, wanted, counts in (("local", b"ipad", "0 1 0 0 -"), ("remote", b"pc", "1 0 0 0 -")):
            (self.ipad / "1.asd").write_bytes(b"ipad")
            (self.pc / "1.asd").write_bytes(b"pc")
            for mode in ("uploadOnly", "twoWay"):
                self.assertEqual(self.sync(mode), "0 0 1 0 -")
                self.assertEqual((self.files(self.ipad)["1.asd"], self.files(self.pc)["1.asd"]), (b"ipad", b"pc"))
            self.assertEqual(self.sync("twoWay", prefer), counts)
            self.assertEqual((self.files(self.ipad)["1.asd"], self.files(self.pc)["1.asd"]), (wanted, wanted))
            self.assertEqual(self.sync(), "0 0 0 0 -")
            # back to a common version that differs from both
            for root in (self.ipad, self.pc): (root / "1.asd").write_bytes(b"common")
            self.assertEqual(self.sync(), "0 0 0 0 -")

    def test_first_sync_with_different_saves_is_a_conflict(self):
        (self.pc / "1.asd").write_bytes(b"pc")
        (self.ipad / "1.asd").write_bytes(b"ipad")
        (self.ipad / "2.asd").write_bytes(b"only ipad")
        self.assertEqual(self.sync(), "0 1 1 0 -")
        self.assertEqual(self.files(self.pc), {"1.asd": b"pc", "2.asd": b"only ipad"})

    def test_deletions_stay_local(self):
        self.start()
        (self.ipad / "2.asd").write_bytes(b"two")
        self.assertEqual(self.sync(), "0 1 0 0 -")
        (self.ipad / "2.asd").unlink()
        (self.pc / "1.asd").unlink()
        self.assertEqual(self.sync(), "0 0 0 0 -")
        self.assertNotIn("2.asd", self.files(self.ipad))
        self.assertIn("2.asd", self.files(self.pc))
        self.assertNotIn("1.asd", self.files(self.pc))
        (self.pc / "2.asd").write_bytes(b"two, newer")
        self.assertEqual(self.sync(), "1 0 0 0 -")
        # every save gone (reinstalled app): take them all again
        shutil.rmtree(self.ipad)
        self.assertEqual(self.sync(), "2 0 0 0 -")
        self.assertEqual(self.files(self.ipad), self.files(self.pc))

    def test_running_game_on_the_pc_is_left_alone(self):
        self.start()
        self.remote.set_running(True)
        (self.ipad / "1.asd").write_bytes(b"ipad")
        self.assertEqual(self.sync(), "0 0 0 1 blocked")
        self.assertEqual((self.pc / "1.asd").read_bytes(), b"one")
        self.remote.set_running(False)
        self.assertEqual(self.sync(), "0 1 0 0 -")

    def test_unreachable_or_cancelled_changes_nothing(self):
        self.start()
        (self.ipad / "1.asd").write_bytes(b"ipad")
        (self.pc / "3.asd").write_bytes(b"three")
        before = self.files(self.ipad), self.files(self.pc)
        good, self.base = self.base, "http://127.0.0.1:9/api/games/shelf/x"
        began = time.time()
        self.assertTrue(self.sync().startswith("error: "))
        self.assertLess(time.time() - began, 5)
        self.base = good
        self.assertTrue(self.sync("twoWay", "none", "0").startswith("error: "))
        self.assertEqual((self.files(self.ipad), self.files(self.pc)), before)
        self.assertEqual(self.sync(), "1 1 0 0 -")

    @unittest.skipIf(REAL, "needs the stand-in")
    def test_lost_connection_and_races(self):
        self.start()
        (self.pc / "1.asd").write_bytes(b"pc 2")
        (self.pc / "3.asd").write_bytes(b"three")
        before = self.files(self.ipad)
        self.remote.down_after = 1
        self.assertTrue(self.sync().startswith("error: "))
        self.assertEqual(self.files(self.ipad), before)  # no mix of old and new
        self.remote.down_after = None
        self.assertEqual(self.sync(), "2 0 0 0 -")
        # the PC saves between the listing and the upload
        (self.ipad / "1.asd").write_bytes(b"ipad")
        self.remote.before_put = lambda: (self.pc / "1.asd").write_bytes(b"pc 3")
        self.assertEqual(self.sync("uploadOnly"), "0 0 1 0 -")
        self.assertEqual((self.pc / "1.asd").read_bytes(), b"pc 3")


if __name__ == "__main__":
    unittest.main()
