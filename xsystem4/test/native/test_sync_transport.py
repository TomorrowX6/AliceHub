#!/usr/bin/env python3
"""Host native C regression tests for shared multi-protocol save sync transport.

Compiles cmake/sync/* + cmake/switch/hub/webdav_sync.c + xsystem4/src/cJSON.c
and exercises:
  1. URL normalization, parsing, and injection/traversal rejection for all 5 protocols
     (WebDAV, SMB, SFTP, FTP/FTPES/FTPS, NFS).
  2. End-to-end Plain FTP save sync (test connection, push, pull, 3-way conflict,
     keep-local & keep-cloud conflict resolution, MLSD + Unix LIST fallback) against
     a real local Python FTP server.
  3. End-to-end Explicit FTPS (AUTH TLS + PROT P) and Implicit FTPS (TLS on connect)
     against a real local OpenSSL TLS FTP server, verifying self-signed rejection vs
     tls_insecure=true opt-in.

Run: PYTHONPATH=xsystem4/test/native python3 -B -m unittest test_sync_transport -v
"""
from __future__ import annotations

import datetime
import io
import os
from pathlib import Path
import shutil
import socket
import ssl
import struct
import subprocess
import tempfile
import threading
import unittest

REPO_ROOT = Path(__file__).resolve().parents[3]
SYNC_DIR = REPO_ROOT / "cmake/sync"
HUB_DIR = REPO_ROOT / "cmake/switch/hub"
XS4_DIR = REPO_ROOT / "xsystem4"


class _MiniFtpServer:
    """Minimal multi-threaded RFC 959 / RFC 3659 / RFC 4217 FTP & FTPS test server."""

    def __init__(
        self,
        root: Path,
        *,
        user: str = "alice",
        password: str = "s3cr3t",
        enable_mlsd: bool = True,
        tls_mode: str = "none",  # "none", "explicit", "implicit"
        ssl_context: ssl.SSLContext | None = None,
        rename_overwrites: bool = True,
        reject_rnto: str | None = None,
        drop_at_command: int = 0,
        extra_listing: bytes = b"",
        missing_message: bytes = b"550 File not found",
    ) -> None:
        self.root = root.resolve()
        self.user = user
        self.password = password
        self.enable_mlsd = enable_mlsd
        self.tls_mode = tls_mode
        self.ssl_context = ssl_context
        # IIS and other servers refuse RNTO when the destination exists.
        self.rename_overwrites = rename_overwrites
        # Refuse every RNTO onto this file name.
        self.reject_rnto = reject_rnto
        # Close the control connection instead of answering the Nth command.
        self.drop_at_command = drop_at_command
        self.commands_seen = 0
        self.extra_listing = extra_listing
        self.missing_message = missing_message
        self._stop = threading.Event()
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self.port = self._sock.getsockname()[1]
        self._sock.listen(16)
        self._sock.settimeout(0.2)
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._stop.set()
        try:
            self._sock.close()
        except OSError:
            pass
        self._thread.join(timeout=3.0)

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            t = threading.Thread(target=self._handle_client, args=(conn,), daemon=True)
            t.start()

    def _resolve(self, cwd: str, raw: str) -> Path:
        raw = raw.strip()
        if not raw:
            rel = cwd
        elif raw.startswith("/"):
            rel = raw
        else:
            rel = (cwd.rstrip("/") + "/" + raw)
        parts = [p for p in rel.split("/") if p and p != "."]
        norm = []
        for p in parts:
            if p == "..":
                if norm:
                    norm.pop()
            else:
                norm.append(p)
        target = (self.root.joinpath(*norm)).resolve()
        if target != self.root and self.root not in target.parents:
            raise PermissionError("path escapes root")
        return target

    def _handle_client(self, raw_conn: socket.socket) -> None:
        conn: socket.socket = raw_conn
        conn.settimeout(5.0)
        pasv_listen: socket.socket | None = None
        rfile = wfile = io.BytesIO()
        try:
            if self.tls_mode == "implicit" and self.ssl_context is not None:
                conn = self.ssl_context.wrap_socket(conn, server_side=True)
            rfile = conn.makefile("rb")
            wfile = conn.makefile("wb")

            def send(line: str) -> None:
                wfile.write((line + "\r\n").encode("utf-8"))
                wfile.flush()

            send("220 AliceHub Test FTP Ready")
            authed = False
            pending_user = ""
            cwd = "/"
            prot_p = False
            rnfr_path: Path | None = None

            while True:
                raw_line = rfile.readline()
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
                if not line:
                    continue
                if " " in line:
                    cmd, arg = line.split(" ", 1)
                else:
                    cmd, arg = line, ""
                cmd_u = cmd.upper()
                self.commands_seen += 1
                if self.commands_seen == self.drop_at_command:
                    # RST, as after an idle timeout or a server crash.
                    conn.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                    break

                if cmd_u == "QUIT":
                    send("221 Goodbye")
                    break
                if cmd_u == "AUTH" and arg.upper() == "TLS" and self.tls_mode == "explicit" and self.ssl_context:
                    send("234 Proceed with TLS")
                    rfile.close()
                    wfile.close()
                    conn = self.ssl_context.wrap_socket(conn, server_side=True)
                    rfile = conn.makefile("rb")
                    wfile = conn.makefile("wb")
                    continue
                if cmd_u == "USER":
                    pending_user = arg
                    send("331 Password required")
                    continue
                if cmd_u == "PASS":
                    if pending_user == self.user and arg == self.password:
                        authed = True
                        send("230 Logged in")
                    else:
                        send("530 Login incorrect")
                    continue
                if not authed:
                    send("530 Please login first")
                    continue
                if cmd_u == "OPTS":
                    send("200 OK")
                    continue
                if cmd_u == "TYPE":
                    send("200 Type set")
                    continue
                if cmd_u == "PBSZ":
                    send("200 PBSZ=0")
                    continue
                if cmd_u == "PROT":
                    prot_p = arg.upper() == "P"
                    send("200 Protection level set")
                    continue
                if cmd_u == "EPSV":
                    if pasv_listen:
                        pasv_listen.close()
                    pasv_listen = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    pasv_listen.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    pasv_listen.bind(("127.0.0.1", 0))
                    pasv_listen.listen(1)
                    pasv_listen.settimeout(5.0)
                    dport = pasv_listen.getsockname()[1]
                    send(f"229 Entering Extended Passive Mode (|||{dport}|)")
                    continue
                if cmd_u == "CWD":
                    try:
                        target = self._resolve(cwd, arg)
                        if target.is_dir():
                            rel = target.relative_to(self.root).as_posix()
                            cwd = "/" if rel == "." else "/" + rel
                            send("250 Directory changed")
                        else:
                            send("550 Not a directory")
                    except Exception:
                        send("550 Failed")
                    continue
                if cmd_u == "MKD":
                    try:
                        target = self._resolve(cwd, arg)
                        if target.exists():
                            send("550 Already exists")
                        else:
                            target.mkdir(parents=False)
                            send(f'257 "{arg}" created')
                    except Exception:
                        send("550 MKD failed")
                    continue
                if cmd_u == "DELE":
                    try:
                        target = self._resolve(cwd, arg)
                        if target.is_file():
                            target.unlink()
                            send("250 Deleted")
                        else:
                            send("550 Not found")
                    except Exception:
                        send("550 Delete failed")
                    continue
                if cmd_u == "RNFR":
                    try:
                        target = self._resolve(cwd, arg)
                        if target.exists():
                            rnfr_path = target
                            send("350 Ready for RNTO")
                        else:
                            send("550 Not found")
                    except Exception:
                        send("550 RNFR failed")
                    continue
                if cmd_u == "RNTO":
                    try:
                        if rnfr_path is None:
                            send("503 Bad sequence")
                            continue
                        dst = self._resolve(cwd, arg)
                        if dst.name == self.reject_rnto or (dst.exists() and not self.rename_overwrites):
                            rnfr_path = None
                            send("550 Cannot create a file when that file already exists")
                            continue
                        rnfr_path.replace(dst)
                        rnfr_path = None
                        send("250 Renamed")
                    except Exception:
                        send("550 Rename failed")
                    continue
                if cmd_u == "MLST":
                    if not self.enable_mlsd:
                        send("502 Command not implemented")
                        continue
                    try:
                        target = self._resolve(cwd, arg)
                        if not target.exists():
                            send("550 Not found")
                            continue
                        st = target.stat()
                        mt = datetime.datetime.fromtimestamp(st.st_mtime, datetime.timezone.utc).strftime("%Y%m%d%H%M%S")
                        if target.is_dir():
                            fact = f"type=dir;modify={mt}; {target.name}"
                        else:
                            fact = f"type=file;size={st.st_size};modify={mt}; {target.name}"
                        send("250-Listing")
                        send(" " + fact)
                        send("250 End")
                    except Exception:
                        send("550 MLST failed")
                    continue
                if cmd_u == "SIZE":
                    try:
                        target = self._resolve(cwd, arg)
                        if target.is_file():
                            send(f"213 {target.stat().st_size}")
                        else:
                            send("550 Not found")
                    except Exception:
                        send("550 SIZE failed")
                    continue
                if cmd_u == "MDTM":
                    try:
                        target = self._resolve(cwd, arg)
                        if target.is_file():
                            mt = datetime.datetime.fromtimestamp(
                                target.stat().st_mtime, datetime.timezone.utc
                            ).strftime("%Y%m%d%H%M%S")
                            send(f"213 {mt}")
                        else:
                            send("550 Not found")
                    except Exception:
                        send("550 MDTM failed")
                    continue
                if cmd_u in ("MLSD", "LIST", "RETR", "STOR"):
                    if cmd_u == "MLSD" and not self.enable_mlsd:
                        send("502 MLSD not implemented")
                        continue
                    if pasv_listen is None:
                        send("425 Use EPSV first")
                        continue
                    try:
                        target = self._resolve(cwd, arg) if arg else self._resolve(cwd, ".")
                    except Exception:
                        send("550 Invalid path")
                        continue
                    if cmd_u == "RETR" and not target.is_file():
                        wfile.write(self.missing_message + b"\r\n")
                        wfile.flush()
                        continue
                    if cmd_u in ("MLSD", "LIST") and not target.is_dir():
                        send("550 Not a directory")
                        continue

                    send("150 Opening data connection")
                    data_conn, _ = pasv_listen.accept()
                    pasv_listen.close()
                    pasv_listen = None
                    data_conn.settimeout(5.0)
                    if prot_p and self.ssl_context is not None:
                        data_conn = self.ssl_context.wrap_socket(data_conn, server_side=True)
                    try:
                        if cmd_u == "MLSD":
                            lines = []
                            for child in sorted(target.iterdir(), key=lambda p: p.name):
                                st = child.stat()
                                mt = datetime.datetime.fromtimestamp(
                                    st.st_mtime, datetime.timezone.utc
                                ).strftime("%Y%m%d%H%M%S")
                                if child.is_dir():
                                    lines.append(f"type=dir;modify={mt}; {child.name}\r\n")
                                elif child.is_file():
                                    lines.append(f"type=file;size={st.st_size};modify={mt}; {child.name}\r\n")
                            data_conn.sendall(self.extra_listing + "".join(lines).encode("utf-8"))
                        elif cmd_u == "LIST":
                            lines = []
                            for child in sorted(target.iterdir(), key=lambda p: p.name):
                                st = child.stat()
                                if child.is_dir():
                                    lines.append(f"drwxr-xr-x 2 user group 4096 Jan 01 12:00 {child.name}\r\n")
                                elif child.is_file():
                                    lines.append(f"-rw-r--r-- 1 user group {st.st_size} Jan 01 12:00 {child.name}\r\n")
                            data_conn.sendall("".join(lines).encode("utf-8"))
                        elif cmd_u == "RETR":
                            data_conn.sendall(target.read_bytes())
                        elif cmd_u == "STOR":
                            chunks = []
                            while True:
                                buf = data_conn.recv(32768)
                                if not buf:
                                    break
                                chunks.append(buf)
                            target.write_bytes(b"".join(chunks))
                    finally:
                        data_conn.close()
                    send("226 Transfer complete")
                    continue
                send(f"502 Unsupported command {cmd_u}")
        except Exception:
            pass
        finally:
            if pasv_listen:
                try:
                    pasv_listen.close()
                except OSError:
                    pass
            for stream in (rfile, wfile):
                try:
                    stream.close()
                except (OSError, ValueError):
                    pass
            try:
                conn.close()
            except OSError:
                pass


def _generate_self_signed_cert(tmp_dir: Path) -> tuple[Path, Path]:
    cert = tmp_dir / "server.crt"
    key = tmp_dir / "server.key"
    subprocess.run(
        [
            "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
            "-keyout", str(key), "-out", str(cert),
            "-days", "1", "-subj", "/CN=127.0.0.1",
            "-addext", "subjectAltName=IP:127.0.0.1,DNS:localhost",
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return cert, key


class SyncTransportNativeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.tmp_path = Path(cls._tmp.name)
        cls.harness_bin = cls.tmp_path / "sync_harness"

        # Compile sync_common.c + sync_ftp.c + webdav_sync.c + cJSON.c against OpenSSL + libcurl
        # (and also compile SMB/SFTP/NFS if local headers are installed; always verifies FTP/FTPS + URL/config/sync).
        harness_src = cls.tmp_path / "harness.c"
        harness_src.write_text(
            r"""
#include "sync_transport.h"
#include "webdav_sync.h"
#include "platform.h"
#include "save_store.h"
#include "save_storage.h"

#include <assert.h>
#include <curl/curl.h>
#include <openssl/evp.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

const HubEngineInfo hub_engines[HUB_ENGINE_COUNT] = {
    {"system3", "System 1-3", ""},
    {"xsystem35", "System 3.5", ""},
    {"xsystem4", "System 4", ""},
};

bool hub_socket_acquire(void) { return true; }
void hub_socket_release(void) {}
void hub_curl_apply_ca(void *curl) { (void)curl; }

void hub_sha256_init(HubSha256 *ctx) {
    memset(ctx, 0, sizeof(*ctx));
    EVP_MD_CTX *md = EVP_MD_CTX_new();
    assert(md != NULL);
    assert(EVP_DigestInit_ex(md, EVP_sha256(), NULL) == 1);
    memcpy(ctx, &md, sizeof(md));
}
void hub_sha256_update(HubSha256 *ctx, const void *data, size_t len) {
    EVP_MD_CTX *md = NULL;
    memcpy(&md, ctx, sizeof(md));
    assert(EVP_DigestUpdate(md, data, len) == 1);
}
void hub_sha256_final(HubSha256 *ctx, uint8_t out[32]) {
    EVP_MD_CTX *md = NULL;
    unsigned int olen = 0;
    memcpy(&md, ctx, sizeof(md));
    assert(EVP_DigestFinal_ex(md, out, &olen) == 1 && olen == 32);
    EVP_MD_CTX_free(md);
}

bool hub_game_save_path(const char *root, const HubGame *game, char out[HUB_PATH_SIZE]) {
    return (size_t)snprintf(out, HUB_PATH_SIZE, "%s/%s/saves/%s", root, hub_engines[game->engine].id, game->name) < HUB_PATH_SIZE;
}
bool hub_save_run(const char *root, const HubGame *game, HubSaveOp op,
                  const atomic_bool *stop, HubSaveResult *result) {
    (void)root; (void)game; (void)op; (void)stop;
    if (result) memset(result, 0, sizeof(*result));
    return true;
}

static void test_url_parsing(void) {
    char out[ALICE_SYNC_URL_SIZE];
    assert(alice_sync_normalize_url(ALICE_SYNC_PROTO_WEBDAV, "dav.example.com/dav/", out, sizeof(out)));
    assert(strcmp(out, "https://dav.example.com/dav") == 0);
    assert(!alice_sync_normalize_url(ALICE_SYNC_PROTO_WEBDAV, "ftp://dav.example.com", out, sizeof(out)));
    assert(!alice_sync_normalize_url(ALICE_SYNC_PROTO_WEBDAV, "smb://nas/share", out, sizeof(out)));

    assert(alice_sync_normalize_url(ALICE_SYNC_PROTO_SMB, "192.168.1.10/Games/", out, sizeof(out)));
    assert(strcmp(out, "smb://192.168.1.10/Games") == 0);
    assert(alice_sync_normalize_url(ALICE_SYNC_PROTO_SMB, "smb://[::1]:4445/Share", out, sizeof(out)));
    assert(strcmp(out, "smb://[::1]:4445/Share") == 0);
    assert(!alice_sync_normalize_url(ALICE_SYNC_PROTO_SMB, "smb://192.168.1.10", out, sizeof(out)));
    assert(!alice_sync_normalize_url(ALICE_SYNC_PROTO_SMB, "smb://user:pass@192.168.1.10/Share", out, sizeof(out)));

    assert(alice_sync_normalize_url(ALICE_SYNC_PROTO_SFTP, "nas.local:2222/", out, sizeof(out)));
    assert(strcmp(out, "sftp://nas.local:2222") == 0);
    assert(alice_sync_normalize_url(ALICE_SYNC_PROTO_SFTP, "sftp://nas.local/srv/saves/", out, sizeof(out)));
    assert(strcmp(out, "sftp://nas.local/srv/saves") == 0);
    assert(!alice_sync_normalize_url(ALICE_SYNC_PROTO_SFTP, "https://nas.local", out, sizeof(out)));

    assert(alice_sync_normalize_url(ALICE_SYNC_PROTO_FTP, "ftp.example.com", out, sizeof(out)));
    assert(strcmp(out, "ftp://ftp.example.com") == 0);
    assert(alice_sync_normalize_url(ALICE_SYNC_PROTO_FTP, "ftpes://nas.local:2121", out, sizeof(out)));
    assert(strcmp(out, "ftpes://nas.local:2121") == 0);
    assert(alice_sync_normalize_url(ALICE_SYNC_PROTO_FTP, "ftps://nas.local", out, sizeof(out)));
    assert(strcmp(out, "ftps://nas.local") == 0);
    assert(!alice_sync_normalize_url(ALICE_SYNC_PROTO_FTP, "http://nas.local", out, sizeof(out)));
    assert(!alice_sync_normalize_url(ALICE_SYNC_PROTO_FTP, "ftp://nas.local\r\nQUIT", out, sizeof(out)));

    assert(alice_sync_normalize_url(ALICE_SYNC_PROTO_NFS, "192.168.1.10/volume1/Games/", out, sizeof(out)));
    assert(strcmp(out, "nfs://192.168.1.10/volume1/Games") == 0);
    assert(!alice_sync_normalize_url(ALICE_SYNC_PROTO_NFS, "nfs://192.168.1.10", out, sizeof(out)));
    assert(!alice_sync_normalize_url(ALICE_SYNC_PROTO_NFS, "nfs://192.168.1.10/export?x=1", out, sizeof(out)));
}

static void write_file(const char *path, const char *content) {
    FILE *fp = fopen(path, "wb");
    assert(fp != NULL);
    fwrite(content, 1, strlen(content), fp);
    fclose(fp);
}

static void read_file_str(const char *path, char *out, size_t cap) {
    FILE *fp = fopen(path, "rb");
    assert(fp != NULL);
    size_t n = fread(out, 1, cap - 1, fp);
    out[n] = '\0';
    fclose(fp);
}

struct cancel_after { int polls, limit; };

static bool cancel_after_limit(void *ctx) {
    struct cancel_after *c = ctx;
    return c->limit > 0 && ++c->polls >= c->limit;
}

int main(int argc, char **argv) {
    if (argc == 6 && strcmp(argv[1], "ftp_upload") == 0) {
        /* argv: ftp_upload <url> <rel_path> <content> <cancel at the Nth poll, 0 = never> */
        char err[ALICE_SYNC_ERR_SIZE] = {0};
        struct cancel_after cancel = { 0, atoi(argv[5]) };
        int rc = 0;
        AliceSyncSession *sess = alice_sync_session_open_params(
            ALICE_SYNC_PROTO_FTP, argv[2], "alice", "s3cr3t", "", "", "", false, 3000,
            NULL, NULL, &rc, err, sizeof(err));
        if (!sess) {
            fprintf(stderr, "OPEN_FAIL %d: %s\n", rc, err);
            return 2;
        }
        rc = alice_sync_upload(sess, argv[3], (const unsigned char *)argv[4], strlen(argv[4]),
                               NULL, false, NULL, cancel_after_limit, &cancel, err, sizeof(err));
        alice_sync_session_close(sess);
        printf("UPLOAD rc=%d polls=%d %s\n", rc, cancel.polls, err);
        return rc == ALICE_SYNC_OK ? 0 : 3;
    }
    if (argc >= 2 && strcmp(argv[1], "urls") == 0) {
        test_url_parsing();
        printf("URLS_OK\n");
        return 0;
    }
    if (argc >= 7 && strcmp(argv[1], "ftp_sync") == 0) {
        /* argv: ftp_sync <url> <user> <pass> <tls_insecure 0|1> <root_a> <root_b> */
        const char *url = argv[2];
        const char *user = argv[3];
        const char *pass = argv[4];
        bool insecure = atoi(argv[5]) != 0;
        const char *root_a = argv[6];
        const char *root_b = argv[7];

        HubWebDavConfig cfg;
        hub_webdav_config_defaults(&cfg);
        cfg.protocol = HUB_SYNC_FTP;
        cfg.enabled = true;
        cfg.tls_insecure = insecure;
        snprintf(cfg.server_url, sizeof(cfg.server_url), "%s", url);
        snprintf(cfg.username, sizeof(cfg.username), "%s", user);
        snprintf(cfg.password, sizeof(cfg.password), "%s", pass);
        snprintf(cfg.remote_path, sizeof(cfg.remote_path), "/AliceHub/Saves");

        char err[160] = {0};
        atomic_bool stop = false;
        if (!hub_webdav_test_connection(&cfg, &stop, err)) {
            fprintf(stderr, "TEST_FAIL: %s\n", err);
            return 2;
        }

        /* Save config round-trip */
        assert(hub_webdav_config_save(root_a, &cfg));
        HubWebDavConfig loaded;
        assert(hub_webdav_config_load(root_a, &loaded));
        assert(loaded.protocol == HUB_SYNC_FTP);
        assert(loaded.tls_insecure == insecure);
        assert(strcmp(loaded.server_url, url) == 0);

        char dir_a[512], dir_b[512], f_a[600], f_b[600];
        snprintf(dir_a, sizeof(dir_a), "%s/save_a", root_a);
        snprintf(dir_b, sizeof(dir_b), "%s/save_b", root_b);
        mkdir(dir_a, 0755);
        mkdir(dir_b, 0755);
        snprintf(f_a, sizeof(f_a), "%s/slot01.asd", dir_a);
        snprintf(f_b, sizeof(f_b), "%s/slot01.asd", dir_b);

        /* 1. Device A creates save and pushes */
        write_file(f_a, "SAVE_V1_FROM_A");
        HubWebDavSummary sum = {0};
        if (!hub_webdav_sync_dir(root_a, &cfg, "Rance10", dir_a, NULL, HUB_WEBDAV_TWO_WAY, &stop, &sum)) {
            fprintf(stderr, "PUSH_A_FAIL: %s\n", sum.error);
            return 3;
        }
        assert(sum.pushed == 1 && sum.pulled == 0 && sum.conflicts == 0);

        /* 2. Device B pulls save from FTP server */
        if (!hub_webdav_sync_dir(root_b, &cfg, "Rance10", dir_b, NULL, HUB_WEBDAV_TWO_WAY, &stop, &sum)) {
            fprintf(stderr, "PULL_B_FAIL: %s\n", sum.error);
            return 4;
        }
        assert(sum.pulled == 1 && sum.pushed == 0 && sum.conflicts == 0);
        char content[128] = {0};
        read_file_str(f_b, content, sizeof(content));
        assert(strcmp(content, "SAVE_V1_FROM_A") == 0);

        /* 3. Divergent edits on A and B -> conflict detected */
        write_file(f_a, "SAVE_V2_FROM_A_LONGER");
        if (!hub_webdav_sync_dir(root_a, &cfg, "Rance10", dir_a, NULL, HUB_WEBDAV_TWO_WAY, &stop, &sum)) {
            fprintf(stderr, "PUSH_A2_FAIL: %s\n", sum.error);
            return 5;
        }
        assert(sum.pushed == 1);

        write_file(f_b, "SAVE_V2_CONFLICT_ON_B");
        if (!hub_webdav_sync_dir(root_b, &cfg, "Rance10", dir_b, NULL, HUB_WEBDAV_TWO_WAY, &stop, &sum)) {
            fprintf(stderr, "SYNC_CONFLICT_FAIL: %s\n", sum.error);
            return 6;
        }
        assert(sum.conflicts == 1);

        HubWebDavConflictList cl = {0};
        assert(hub_webdav_list_conflicts(root_b, &cfg, "Rance10", dir_b, &cl));
        assert(cl.count == 1 && strcmp(cl.items[0].rel_path, "slot01.asd") == 0);
        hub_webdav_conflict_list_free(&cl);

        /* 4. Resolve conflict on B by keeping local -> pushes B's version to server */
        if (!hub_webdav_resolve_conflict(root_b, &cfg, "Rance10", dir_b, NULL,
                                         "slot01.asd", HUB_WEBDAV_KEEP_LOCAL, &stop, err)) {
            fprintf(stderr, "RESOLVE_FAIL: %s\n", err);
            return 7;
        }

        /* 5. Device A pulls B's resolved save */
        if (!hub_webdav_sync_dir(root_a, &cfg, "Rance10", dir_a, NULL, HUB_WEBDAV_TWO_WAY, &stop, &sum)) {
            fprintf(stderr, "PULL_A_FINAL_FAIL: %s\n", sum.error);
            return 8;
        }
        assert(sum.pulled == 1 && sum.conflicts == 0);
        read_file_str(f_a, content, sizeof(content));
        assert(strcmp(content, "SAVE_V2_CONFLICT_ON_B") == 0);

        printf("FTP_SYNC_OK\n");
        return 0;
    }
    return 1;
}
""",
            encoding="utf-8",
        )

        cmd = [
            "gcc", "-std=gnu11", "-Wall", "-Wextra", "-Wno-unused-parameter",
            "-DALICEHUB_LINUX", "-DALICEHUB_HAS_SYNC_TRANSPORT=1",
            "-DALICEHUB_SYNC_HAS_FTP=1", "-DALICEHUB_SYNC_TLS_OPENSSL=1",
            f"-I{SYNC_DIR}", f"-I{HUB_DIR}", f"-I{XS4_DIR}/include", f"-I{XS4_DIR}/src",
            str(harness_src),
            str(SYNC_DIR / "sync_common.c"),
            str(SYNC_DIR / "sync_hostkey.c"),
            str(SYNC_DIR / "sync_ftp.c"),
            str(HUB_DIR / "webdav_sync.c"),
            str(XS4_DIR / "src/cJSON.c"),
            "-lcurl", "-lssl", "-lcrypto", "-lpthread",
            "-o", str(cls.harness_bin),
        ]
        subprocess.run(cmd, check=True)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_protocol_url_normalization_and_validation(self) -> None:
        res = subprocess.run([str(self.harness_bin), "urls"], capture_output=True, text=True, check=True)
        self.assertIn("URLS_OK", res.stdout)

    def test_plain_ftp_end_to_end_sync_with_mlsd(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            srv_root = base / "srv"
            root_a = base / "a"
            root_b = base / "b"
            srv_root.mkdir()
            root_a.mkdir()
            root_b.mkdir()
            srv = _MiniFtpServer(srv_root, enable_mlsd=True, tls_mode="none")
            try:
                res = subprocess.run(
                    [str(self.harness_bin), "ftp_sync", f"ftp://127.0.0.1:{srv.port}", "alice", "s3cr3t", "0", str(root_a), str(root_b)],
                    capture_output=True, text=True, check=True,
                )
                self.assertIn("FTP_SYNC_OK", res.stdout)
                self.assertEqual((srv_root / "AliceHub/Saves/Rance10/slot01.asd").read_bytes(), b"SAVE_V2_CONFLICT_ON_B")
            finally:
                srv.close()

    def test_plain_ftp_end_to_end_sync_with_list_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            srv_root = base / "srv"
            root_a = base / "a"
            root_b = base / "b"
            srv_root.mkdir()
            root_a.mkdir()
            root_b.mkdir()
            srv = _MiniFtpServer(srv_root, enable_mlsd=False, tls_mode="none")
            try:
                res = subprocess.run(
                    [str(self.harness_bin), "ftp_sync", f"ftp://127.0.0.1:{srv.port}", "alice", "s3cr3t", "0", str(root_a), str(root_b)],
                    capture_output=True, text=True, check=True,
                )
                self.assertIn("FTP_SYNC_OK", res.stdout)
            finally:
                srv.close()

    def test_explicit_ftps_and_tls_verification(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            cert, key = _generate_self_signed_cert(base)
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(certfile=str(cert), keyfile=str(key))
            srv_root = base / "srv"
            root_a = base / "a"
            root_b = base / "b"
            srv_root.mkdir()
            root_a.mkdir()
            root_b.mkdir()
            srv = _MiniFtpServer(srv_root, enable_mlsd=True, tls_mode="explicit", ssl_context=ctx)
            try:
                # Strict TLS must reject self-signed cert
                strict = subprocess.run(
                    [str(self.harness_bin), "ftp_sync", f"ftpes://127.0.0.1:{srv.port}", "alice", "s3cr3t", "0", str(root_a), str(root_b)],
                    capture_output=True, text=True,
                )
                self.assertNotEqual(strict.returncode, 0)
                self.assertIn("TLS handshake failed", strict.stderr)

                # Opt-in tls_insecure=1 must complete full sync over Explicit FTPS
                ok = subprocess.run(
                    [str(self.harness_bin), "ftp_sync", f"ftpes://127.0.0.1:{srv.port}", "alice", "s3cr3t", "1", str(root_a), str(root_b)],
                    capture_output=True, text=True, check=True,
                )
                self.assertIn("FTP_SYNC_OK", ok.stdout)
            finally:
                srv.close()

    def test_implicit_ftps_end_to_end_sync(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            cert, key = _generate_self_signed_cert(base)
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(certfile=str(cert), keyfile=str(key))
            srv_root = base / "srv"
            root_a = base / "a"
            root_b = base / "b"
            srv_root.mkdir()
            root_a.mkdir()
            root_b.mkdir()
            srv = _MiniFtpServer(srv_root, enable_mlsd=True, tls_mode="implicit", ssl_context=ctx)
            try:
                ok = subprocess.run(
                    [str(self.harness_bin), "ftp_sync", f"ftps://127.0.0.1:{srv.port}", "alice", "s3cr3t", "1", str(root_a), str(root_b)],
                    capture_output=True, text=True, check=True,
                )
                self.assertIn("FTP_SYNC_OK", ok.stdout)
            finally:
                srv.close()

    def test_ftp_auth_failure_reports_error(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            srv_root = base / "srv"
            root_a = base / "a"
            root_b = base / "b"
            srv_root.mkdir()
            root_a.mkdir()
            root_b.mkdir()
            srv = _MiniFtpServer(srv_root, enable_mlsd=True, tls_mode="none")
            try:
                bad = subprocess.run(
                    [str(self.harness_bin), "ftp_sync", f"ftp://127.0.0.1:{srv.port}", "alice", "wrong", "0", str(root_a), str(root_b)],
                    capture_output=True, text=True,
                )
                self.assertNotEqual(bad.returncode, 0)
                self.assertIn("authentication failed", bad.stderr.lower())
            finally:
                srv.close()

    def _replace_save(self, srv: _MiniFtpServer, cancel_at: int = 0) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(self.harness_bin), "ftp_upload", f"ftp://127.0.0.1:{srv.port}", "saves/slot01.asd", "NEW", str(cancel_at)],
            capture_output=True, text=True, timeout=30,
        )

    @staticmethod
    def _seed_old_save(root: Path) -> Path:
        save = root / "saves/slot01.asd"
        save.parent.mkdir(parents=True)
        save.write_bytes(b"OLD")
        return save

    def test_replace_on_server_that_refuses_to_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            save = self._seed_old_save(Path(td))
            srv = _MiniFtpServer(Path(td), rename_overwrites=False)
            try:
                res = self._replace_save(srv)
            finally:
                srv.close()
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertEqual(save.read_bytes(), b"NEW")
            self.assertEqual([p.name for p in save.parent.iterdir()], ["slot01.asd"])

    def test_rejected_rename_keeps_the_remote_save(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            save = self._seed_old_save(Path(td))
            srv = _MiniFtpServer(Path(td), reject_rnto="slot01.asd")
            try:
                res = self._replace_save(srv)
            finally:
                srv.close()
            self.assertEqual(res.returncode, 3, res.stdout + res.stderr)
            # The save cannot be moved back either, so it must survive under the name in the error.
            kept = [p for p in save.parent.iterdir() if p.read_bytes() == b"OLD"]
            self.assertEqual(len(kept), 1, list(save.parent.iterdir()))
            self.assertIn(kept[0].name, res.stdout)

    def test_cancel_at_any_point_keeps_a_remote_save(self) -> None:
        # The launch-time sync cancels itself after 15 seconds, wherever it happens to be.
        for cancel_at in range(1, 200):
            with self.subTest(cancel_at=cancel_at), tempfile.TemporaryDirectory() as td:
                save = self._seed_old_save(Path(td))
                srv = _MiniFtpServer(Path(td), rename_overwrites=False)
                try:
                    res = self._replace_save(srv, cancel_at)
                finally:
                    srv.close()
                self.assertTrue(save.is_file(), res.stdout + res.stderr)
                self.assertEqual(save.read_bytes(), b"NEW" if res.returncode == 0 else b"OLD")
                if res.returncode == 0:
                    break
        else:
            self.fail("upload never completed")

    def test_dropped_connection_keeps_a_remote_save_and_does_not_kill_the_process(self) -> None:
        for drop_at in range(1, 200):
            with self.subTest(drop_at=drop_at), tempfile.TemporaryDirectory() as td:
                save = self._seed_old_save(Path(td))
                srv = _MiniFtpServer(Path(td), rename_overwrites=False, drop_at_command=drop_at)
                try:
                    res = self._replace_save(srv)
                    dropped = srv.commands_seen >= drop_at
                finally:
                    srv.close()
                self.assertGreaterEqual(res.returncode, 0, f"killed by signal {-res.returncode}")
                contents = {p.read_bytes() for p in save.parent.iterdir()}
                self.assertTrue(contents & {b"OLD", b"NEW"}, contents)
                if not dropped:
                    break
        else:
            self.fail("connection was always dropped")


JNI_CLIENT = r"""
package io.github.kichikuou.xsystem4;

import java.nio.charset.StandardCharsets;

public class NativeSyncClient {
    static native long nativeOpenSession(int protocol, String url, String user, String password, String remotePath,
        String smbDomain, String sshKey, boolean tlsInsecure, int timeoutMs, String[] error);
    static native void nativeCloseSession(long handle);
    static native String[] nativeListDir(long handle, String dir, String parent, String[] error);
    static native int nativeUpload(long handle, String path, byte[] data, String expected, boolean createOnly,
        String[] meta, String[] error);
    static native byte[] nativeDownload(long handle, String path, String[] error);

    static void print(String label, String text) {
        StringBuilder out = new StringBuilder(label).append(' ');
        for (char c : text.toCharArray())
            out.append(c < 0x7f ? String.valueOf(c) : String.format("\\u%04x", (int) c));
        System.out.println(out);
    }

    public static void main(String[] args) {
        System.load(args[0]);
        String[] error = {null};
        long session = nativeOpenSession(3, args[1], "alice", "s3cr3t", "", "", "", false, 3000, error);
        if (session == 0)
            throw new IllegalStateException(error[0]);
        String name = "save \u5170\u65af \uD83D\uDE00.asd";
        byte[] data = "DATA".getBytes(StandardCharsets.US_ASCII);
        System.out.println("upload " + nativeUpload(session, name, data, null, true, new String[2], error));
        String[] list = nativeListDir(session, "", "", error);
        for (int i = 0; i < list.length; i += 6)
            print("entry", list[i]);
        System.out.println("roundtrip " + name.equals(list[list.length - 6]));
        nativeDownload(session, "missing", error);
        print("error", error[0]);
        nativeCloseSession(session);
    }
}
"""


@unittest.skipUnless(shutil.which("javac") and shutil.which("java"), "JDK not available")
class SyncJniTests(unittest.TestCase):
    def test_file_names_and_server_messages_survive_the_jni_boundary(self) -> None:
        java_home = Path(shutil.which("javac")).resolve().parents[1]
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            root = tmp / "srv"
            root.mkdir()
            source = tmp / "NativeSyncClient.java"
            source.write_text(JNI_CLIENT, encoding="utf-8")
            library = tmp / "libsync_jni.so"
            subprocess.run(["javac", "-d", str(tmp), str(source)], check=True)
            subprocess.run(
                ["cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror", "-shared", "-fPIC", "-DALICEHUB_SYNC_HAS_FTP=1",
                 f"-I{SYNC_DIR}", f"-I{java_home / 'include'}", f"-I{java_home / 'include/linux'}",
                 str(REPO_ROOT / "sync_jni/sync_jni.c"), str(SYNC_DIR / "sync_common.c"),
                 str(SYNC_DIR / "sync_hostkey.c"), str(SYNC_DIR / "sync_ftp.c"),
                 "-lpthread", "-o", str(library)],
                check=True,
            )
            # A GBK listing entry, and an error message that ends in the middle of a character.
            srv = _MiniFtpServer(
                root,
                extra_listing=b"type=file;size=1;modify=20260101000000; \xc0\xbc\xcb\xb9.asd\r\n",
                missing_message=b"450 \xe6\x89\xbe\xe4\xb8\x8d\xe5",
            )
            try:
                run = subprocess.run(
                    ["java", "-Xcheck:jni", "-cp", str(tmp), "io.github.kichikuou.xsystem4.NativeSyncClient",
                     str(library), f"ftp://127.0.0.1:{srv.port}"],
                    capture_output=True, text=True, timeout=60,
                )
            finally:
                srv.close()
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertEqual([p.name for p in root.iterdir()], ["save 兰斯 😀.asd"], run.stdout)
            self.assertIn("roundtrip true", run.stdout)
            self.assertIn("entry \\ufffd\\ufffd\\u02f9.asd", run.stdout)
            self.assertIn("error -8:FTP RETR failed (450): 450 \\u627e\\u4e0d\\ufffd", run.stdout)

    def test_upload_racy_window_empty_meta_tag_returns_conflict(self) -> None:
        harness = r"""
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#include "sync_transport.h"

int main(int argc, char **argv) {
    assert(argc == 2);
    AliceSyncEndpoint ep;
    alice_sync_endpoint_init(&ep, ALICE_SYNC_PROTO_FTP, argv[1], "alice", "s3cr3t", "", "", "", false, 5000);
    char err[ALICE_SYNC_ERR_SIZE] = {0};
    AliceSyncSession *sess = alice_sync_session_open(&ep, NULL, NULL, err, sizeof(err));
    assert(sess != NULL);
    /* Remote file was just written within +/-2s of now, so stat_file produces an empty meta_tag.
       An upload supplying an expected_meta_tag must treat empty existing meta_tag as CONFLICT. */
    AliceSyncEntry out;
    const unsigned char payload[] = "OVERWRITE";
    AliceSyncResult rc = alice_sync_upload(
        sess, "slot1.asd", payload, sizeof(payload) - 1,
        "m:1700000000:3", false, &out, NULL, NULL, err, sizeof(err));
    alice_sync_session_close(sess);
    if (rc != ALICE_SYNC_ERR_CONFLICT) {
        fprintf(stderr, "expected ALICE_SYNC_ERR_CONFLICT (%d), got %d (%s)\n",
                (int)ALICE_SYNC_ERR_CONFLICT, (int)rc, err);
        return 1;
    }
    return 0;
}
"""
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            root = tmp / "srv"
            root.mkdir()
            target = root / "slot1.asd"
            target.write_bytes(b"NEW")
            # Ensure mtime is right now (within +/-2s racy window)
            now = datetime.datetime.now(datetime.timezone.utc).timestamp()
            os.utime(target, (now, now))
            src = tmp / "racy_test.c"
            exe = tmp / "racy_test"
            src.write_text(harness, encoding="utf-8")
            subprocess.run(
                ["cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror", "-DALICEHUB_SYNC_HAS_FTP=1",
                 f"-I{SYNC_DIR}", str(src), str(SYNC_DIR / "sync_common.c"),
                 str(SYNC_DIR / "sync_hostkey.c"), str(SYNC_DIR / "sync_ftp.c"),
                 "-lpthread", "-o", str(exe)],
                check=True,
            )
            srv = _MiniFtpServer(root)
            try:
                res = subprocess.run([str(exe), f"ftp://127.0.0.1:{srv.port}"],
                                     capture_output=True, text=True, timeout=30)
            finally:
                srv.close()
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertEqual(target.read_bytes(), b"NEW")

    def test_smb_download_open_maps_errors_without_hardcoded_enoent(self) -> None:
        fake_smb_hdr = r"""
#pragma once
#include <stdint.h>
struct smb2_context { const char *err; };
struct smb2fh { int dummy; };
struct smb2dir { int dummy; };
struct smb2_url { const char *share; const char *path; };
enum { SMB2_TYPE_FILE = 0, SMB2_TYPE_DIRECTORY = 1 };
struct smb2_stat_64 {
    uint32_t smb2_type;
    uint64_t smb2_size;
    uint64_t smb2_mtime;
    uint64_t smb2_mtime_nsec;
    uint64_t smb2_ino;
};
struct smb2dirent { const char *name; struct smb2_stat_64 st; };
static inline const char *smb2_get_error(struct smb2_context *c) { return c ? c->err : ""; }
static inline struct smb2fh *smb2_open(struct smb2_context *c, const char *p, int f) { (void)c; (void)p; (void)f; return NULL; }
static inline int smb2_fstat(struct smb2_context *c, struct smb2fh *fh, struct smb2_stat_64 *st) { (void)c;(void)fh;(void)st; return -1; }
static inline int smb2_close(struct smb2_context *c, struct smb2fh *fh) { (void)c;(void)fh; return 0; }
static inline int smb2_read(struct smb2_context *c, struct smb2fh *fh, uint8_t *b, uint32_t n) { (void)c;(void)fh;(void)b;(void)n; return -1; }
static inline int smb2_pread(struct smb2_context *c, struct smb2fh *fh, uint8_t *b, uint32_t n, uint64_t o) { (void)c;(void)fh;(void)b;(void)n;(void)o; return -1; }
static inline int smb2_write(struct smb2_context *c, struct smb2fh *fh, const uint8_t *b, uint32_t n) { (void)c;(void)fh;(void)b;(void)n; return -1; }
static inline int smb2_pwrite(struct smb2_context *c, struct smb2fh *fh, const uint8_t *b, uint32_t n, uint64_t o) { (void)c;(void)fh;(void)b;(void)n;(void)o; return -1; }
static inline int smb2_stat(struct smb2_context *c, const char *p, struct smb2_stat_64 *st) { (void)c;(void)p;(void)st; return -1; }
static inline struct smb2dir *smb2_opendir(struct smb2_context *c, const char *p) { (void)c;(void)p; return NULL; }
static inline struct smb2dirent *smb2_readdir(struct smb2_context *c, struct smb2dir *d) { (void)c;(void)d; return NULL; }
static inline void smb2_closedir(struct smb2_context *c, struct smb2dir *d) { (void)c;(void)d; }
static inline int smb2_mkdir(struct smb2_context *c, const char *p) { (void)c;(void)p; return -1; }
static inline int smb2_rename(struct smb2_context *c, const char *a, const char *b) { (void)c;(void)a;(void)b; return -1; }
static inline int smb2_unlink(struct smb2_context *c, const char *p) { (void)c;(void)p; return -1; }
static inline struct smb2_context *smb2_init_context(void) { return NULL; }
static inline void smb2_destroy_context(struct smb2_context *c) { (void)c; }
static inline void smb2_set_security_mode(struct smb2_context *c, uint16_t m) { (void)c;(void)m; }
static inline void smb2_set_timeout(struct smb2_context *c, int t) { (void)c;(void)t; }
static inline void smb2_set_user(struct smb2_context *c, const char *u) { (void)c;(void)u; }
static inline void smb2_set_password(struct smb2_context *c, const char *p) { (void)c;(void)p; }
static inline void smb2_set_domain(struct smb2_context *c, const char *d) { (void)c;(void)d; }
static inline int smb2_connect_share(struct smb2_context *c, const char *s, const char *sh, const char *u) { (void)c;(void)s;(void)sh;(void)u; return -1; }
static inline int smb2_disconnect_share(struct smb2_context *c) { (void)c; return 0; }
static inline uint32_t smb2_get_max_read_size(struct smb2_context *c) { (void)c; return 65536; }
static inline uint32_t smb2_get_max_write_size(struct smb2_context *c) { (void)c; return 65536; }
static inline void smb2_set_authentication(struct smb2_context *c, int m) { (void)c;(void)m; }
#define SMB2_NEGOTIATE_SIGNING_ENABLED 0x0001
#define SMB2_SEC_NTLMSSP 0x0002
"""
        harness = r"""
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "sync_smb.c"

int main(void) {
    struct smb2_context ctx = {0};
    SmbImpl impl = { .smb2 = &ctx, .max_read = 65536, .max_write = 65536 };
    AliceSyncSession sess;
    memset(&sess, 0, sizeof(sess));
    sess.impl = &impl;

    unsigned char *data = NULL;
    size_t len = 0;
    char err[ALICE_SYNC_ERR_SIZE] = {0};

    ctx.err = "STATUS_ACCESS_DENIED (0xc0000022)";
    assert(smb_download(&sess, "save.asd", 1024, &data, &len, NULL, NULL, err, sizeof(err)) == ALICE_SYNC_ERR_AUTH);

    ctx.err = "STATUS_SHARING_VIOLATION (0xc0000043)";
    assert(smb_download(&sess, "save.asd", 1024, &data, &len, NULL, NULL, err, sizeof(err)) == ALICE_SYNC_ERR_IO);

    ctx.err = "STATUS_OBJECT_NAME_NOT_FOUND (0xc0000034)";
    assert(smb_download(&sess, "save.asd", 1024, &data, &len, NULL, NULL, err, sizeof(err)) == ALICE_SYNC_ERR_NOT_FOUND);
    return 0;
}
"""
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            (tmp / "smb2").mkdir()
            (tmp / "smb2/smb2.h").write_text(fake_smb_hdr, encoding="utf-8")
            (tmp / "smb2/libsmb2.h").write_text("/* stub */\n", encoding="utf-8")
            src = tmp / "smb_test.c"
            exe = tmp / "smb_test"
            src.write_text(harness, encoding="utf-8")
            subprocess.run(
                ["cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror", "-DALICEHUB_SYNC_HAS_SMB=1",
                 f"-I{tmp}", f"-I{SYNC_DIR}", str(src), str(SYNC_DIR / "sync_common.c"),
                 str(SYNC_DIR / "sync_hostkey.c"), "-o", str(exe)],
                check=True,
            )
            res = subprocess.run([str(exe)], capture_output=True, text=True, timeout=30)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_sync_jni_clears_pending_exceptions_guards_overflow_and_forwards_open_codes(self) -> None:
        harness = r"""
#include <assert.h>
#include <limits.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* Minimal strict mock JNI layer that aborts if any JNI call runs with a pending exception. */
typedef uint8_t jboolean;
typedef int8_t jbyte;
typedef uint16_t jchar;
typedef int32_t jint;
typedef int64_t jlong;
typedef int32_t jsize;
typedef void *jobject;
typedef jobject jclass;
typedef jobject jstring;
typedef jobject jarray;
typedef jobject jobjectArray;
typedef jobject jbyteArray;
#define JNI_TRUE 1
#define JNI_FALSE 0
#define JNI_ABORT 2
#define JNIEXPORT
#define JNICALL

typedef struct MockString {
    char utf8[512];
    jchar utf16[512];
    jsize len;
} MockString;

typedef struct MockObjArray {
    jsize len;
    MockString *items[16];
} MockObjArray;

typedef struct MockByteArray {
    jsize len;
    jbyte data[16];
} MockByteArray;

typedef struct MockEnvState {
    bool exception_pending;
    bool fail_find_class;
    bool fail_new_object_array;
    bool fail_new_byte_array;
    bool fail_get_byte_array_elements;
    int fail_get_string_chars_at;
    int get_string_chars_calls;
    int fail_new_string_at;
    int new_string_calls;
} MockEnvState;

static MockEnvState g_env;

static void check_no_pending(const char *fn) {
    if (g_env.exception_pending) {
        fprintf(stderr, "ART JNI FATAL: %s called with pending exception!\n", fn);
        abort();
    }
}

struct JNINativeInterface_;
typedef const struct JNINativeInterface_ *JNIEnv;

struct JNINativeInterface_ {
    jboolean (*ExceptionCheck)(JNIEnv *);
    void (*ExceptionClear)(JNIEnv *);
    const jchar *(*GetStringChars)(JNIEnv *, jstring, jboolean *);
    jsize (*GetStringLength)(JNIEnv *, jstring);
    void (*ReleaseStringChars)(JNIEnv *, jstring, const jchar *);
    jstring (*NewString)(JNIEnv *, const jchar *, jsize);
    jstring (*NewStringUTF)(JNIEnv *, const char *);
    jsize (*GetArrayLength)(JNIEnv *, jarray);
    void (*SetObjectArrayElement)(JNIEnv *, jobjectArray, jsize, jobject);
    void (*DeleteLocalRef)(JNIEnv *, jobject);
    jclass (*FindClass)(JNIEnv *, const char *);
    jobjectArray (*NewObjectArray)(JNIEnv *, jsize, jclass, jobject);
    jbyteArray (*NewByteArray)(JNIEnv *, jsize);
    void (*SetByteArrayRegion)(JNIEnv *, jbyteArray, jsize, jsize, const jbyte *);
    jbyte *(*GetByteArrayElements)(JNIEnv *, jbyteArray, jboolean *);
    void (*ReleaseByteArrayElements)(JNIEnv *, jbyteArray, jbyte *, jint);
};

static jboolean m_ExceptionCheck(JNIEnv *e) { (void)e; return g_env.exception_pending ? JNI_TRUE : JNI_FALSE; }
static void m_ExceptionClear(JNIEnv *e) { (void)e; g_env.exception_pending = false; }
static const jchar *m_GetStringChars(JNIEnv *e, jstring s, jboolean *ic) {
    (void)e; (void)ic; check_no_pending("GetStringChars");
    g_env.get_string_chars_calls++;
    if (g_env.fail_get_string_chars_at > 0 && g_env.get_string_chars_calls == g_env.fail_get_string_chars_at) {
        g_env.exception_pending = true;
        return NULL;
    }
    return s ? ((MockString *)s)->utf16 : NULL;
}
static jsize m_GetStringLength(JNIEnv *e, jstring s) {
    (void)e; check_no_pending("GetStringLength");
    return s ? ((MockString *)s)->len : 0;
}
static void m_ReleaseStringChars(JNIEnv *e, jstring s, const jchar *c) {
    (void)e; (void)s; (void)c; check_no_pending("ReleaseStringChars");
}
static jstring m_NewString(JNIEnv *e, const jchar *chars, jsize len) {
    (void)e; check_no_pending("NewString");
    g_env.new_string_calls++;
    if (g_env.fail_new_string_at > 0 && g_env.new_string_calls == g_env.fail_new_string_at) {
        g_env.exception_pending = true;
        return NULL;
    }
    MockString *ms = calloc(1, sizeof(*ms));
    jsize n = len < 511 ? len : 511;
    for (jsize i = 0; i < n; ++i) {
        ms->utf16[i] = chars[i];
        ms->utf8[i] = chars[i] < 128 ? (char)chars[i] : '?';
    }
    ms->len = n;
    return (jstring)ms;
}
static jstring m_NewStringUTF(JNIEnv *e, const char *s) {
    (void)e; check_no_pending("NewStringUTF");
    MockString *ms = calloc(1, sizeof(*ms));
    snprintf(ms->utf8, sizeof(ms->utf8), "%s", s ? s : "");
    ms->len = (jsize)strlen(ms->utf8);
    return (jstring)ms;
}
static jsize m_GetArrayLength(JNIEnv *e, jarray a) {
    (void)e; check_no_pending("GetArrayLength");
    return a ? ((MockObjArray *)a)->len : 0;
}
static void m_SetObjectArrayElement(JNIEnv *e, jobjectArray a, jsize idx, jobject v) {
    (void)e; check_no_pending("SetObjectArrayElement");
    MockObjArray *arr = (MockObjArray *)a;
    if (idx >= 0 && idx < arr->len && idx < 16) {
        MockString *copy = calloc(1, sizeof(*copy));
        *copy = *(MockString *)v;
        arr->items[idx] = copy;
    }
}
static void m_DeleteLocalRef(JNIEnv *e, jobject o) { (void)e; free(o); }
static jclass m_FindClass(JNIEnv *e, const char *name) {
    (void)e; (void)name; check_no_pending("FindClass");
    if (g_env.fail_find_class) { g_env.exception_pending = true; return NULL; }
    return calloc(1, 1);
}
static jobjectArray m_NewObjectArray(JNIEnv *e, jsize len, jclass cls, jobject init) {
    (void)e; (void)cls; (void)init; check_no_pending("NewObjectArray");
    if (g_env.fail_new_object_array) { g_env.exception_pending = true; return NULL; }
    MockObjArray *arr = calloc(1, sizeof(*arr));
    arr->len = len;
    return (jobjectArray)arr;
}
static jbyteArray m_NewByteArray(JNIEnv *e, jsize len) {
    (void)e; check_no_pending("NewByteArray");
    if (g_env.fail_new_byte_array) { g_env.exception_pending = true; return NULL; }
    MockByteArray *arr = calloc(1, sizeof(*arr));
    arr->len = len;
    return (jbyteArray)arr;
}
static void m_SetByteArrayRegion(JNIEnv *e, jbyteArray a, jsize s, jsize l, const jbyte *b) {
    (void)e; (void)a; (void)s; (void)l; (void)b; check_no_pending("SetByteArrayRegion");
}
static jbyte *m_GetByteArrayElements(JNIEnv *e, jbyteArray a, jboolean *ic) {
    (void)e; (void)ic; check_no_pending("GetByteArrayElements");
    if (g_env.fail_get_byte_array_elements) { g_env.exception_pending = true; return NULL; }
    return ((MockByteArray *)a)->data;
}
static void m_ReleaseByteArrayElements(JNIEnv *e, jbyteArray a, jbyte *b, jint m) {
    (void)e; (void)a; (void)b; (void)m; check_no_pending("ReleaseByteArrayElements");
}

static const struct JNINativeInterface_ g_vtable = {
    .ExceptionCheck = m_ExceptionCheck,
    .ExceptionClear = m_ExceptionClear,
    .GetStringChars = m_GetStringChars,
    .GetStringLength = m_GetStringLength,
    .ReleaseStringChars = m_ReleaseStringChars,
    .NewString = m_NewString,
    .NewStringUTF = m_NewStringUTF,
    .GetArrayLength = m_GetArrayLength,
    .SetObjectArrayElement = m_SetObjectArrayElement,
    .DeleteLocalRef = m_DeleteLocalRef,
    .FindClass = m_FindClass,
    .NewObjectArray = m_NewObjectArray,
    .NewByteArray = m_NewByteArray,
    .SetByteArrayRegion = m_SetByteArrayRegion,
    .GetByteArrayElements = m_GetByteArrayElements,
    .ReleaseByteArrayElements = m_ReleaseByteArrayElements,
};

#include "sync_transport.h"

/* Stubbed sync_transport entry points */
static int g_stub_open_rc = ALICE_SYNC_OK;
static const char *g_stub_open_err = "";
static size_t g_stub_list_count = 0;
static int g_upload_calls = 0;
static int g_delete_calls = 0;
static int g_ensure_dir_calls = 0;
static int g_download_calls = 0;
static int g_list_dir_calls = 0;
static int g_known_hosts_calls = 0;

bool alice_sync_protocol_is_supported(AliceSyncProtocol p) { (void)p; return true; }
bool alice_sync_normalize_url(AliceSyncProtocol p, const char *r, char *o, size_t c) { (void)p;(void)r;(void)o;(void)c; return false; }
void alice_sync_set_known_hosts_file(const char *p) { (void)p; g_known_hosts_calls++; }
AliceSyncResult alice_sync_test(const AliceSyncEndpoint *ep, AliceSyncCancelFn cf, void *cc, char *e, size_t ec) {
    (void)ep;(void)cf;(void)cc;(void)e;(void)ec; return ALICE_SYNC_OK;
}
AliceSyncSession *alice_sync_session_open_params(AliceSyncProtocol p, const char *u, const char *us, const char *pw,
    const char *rp, const char *sd, const char *sk, bool ti, int to,
    AliceSyncCancelFn cf, void *cc, int *out_rc, char *err, size_t err_cap) {
    (void)p;(void)u;(void)us;(void)pw;(void)rp;(void)sd;(void)sk;(void)ti;(void)to;(void)cf;(void)cc;
    if (out_rc) *out_rc = g_stub_open_rc;
    if (err && err_cap > 0) snprintf(err, err_cap, "%s", g_stub_open_err);
    return g_stub_open_rc == ALICE_SYNC_OK ? (AliceSyncSession *)0x1 : NULL;
}
void alice_sync_session_close(AliceSyncSession *s) { (void)s; }
AliceSyncResult alice_sync_ensure_dir(AliceSyncSession *s, const char *d, AliceSyncCancelFn cf, void *cc, char *e, size_t ec) {
    (void)s;(void)d;(void)cf;(void)cc;(void)e;(void)ec; g_ensure_dir_calls++; return ALICE_SYNC_OK;
}
AliceSyncResult alice_sync_list_dir(AliceSyncSession *s, const char *d, const char *p, AliceSyncEntryList *out,
    AliceSyncCancelFn cf, void *cc, char *e, size_t ec) {
    (void)s;(void)d;(void)p;(void)cf;(void)cc;(void)e;(void)ec;
    g_list_dir_calls++;
    out->count = g_stub_list_count;
    if (g_stub_list_count > 0 && g_stub_list_count <= 4) {
        out->items = calloc(g_stub_list_count, sizeof(AliceSyncEntry));
        for (size_t i = 0; i < g_stub_list_count; ++i) {
            snprintf(out->items[i].name, sizeof(out->items[i].name), "a.asd");
            snprintf(out->items[i].rel_path, sizeof(out->items[i].rel_path), "a.asd");
        }
    }
    return ALICE_SYNC_OK;
}
void alice_sync_entry_list_free(AliceSyncEntryList *l) { free(l->items); l->items = NULL; l->count = 0; }
AliceSyncResult alice_sync_download(AliceSyncSession *s, const char *p, size_t m, unsigned char **od, size_t *ol,
    AliceSyncCancelFn cf, void *cc, char *e, size_t ec) {
    (void)s;(void)p;(void)m;(void)cf;(void)cc;(void)e;(void)ec;
    g_download_calls++;
    *od = malloc(4); memcpy(*od, "DATA", 4); *ol = 4; return ALICE_SYNC_OK;
}
void alice_sync_free(void *p) { free(p); }
AliceSyncResult alice_sync_upload(AliceSyncSession *s, const char *p, const unsigned char *d, size_t l,
    const char *em, bool co, AliceSyncEntry *oe, AliceSyncCancelFn cf, void *cc, char *e, size_t ec) {
    (void)s;(void)p;(void)d;(void)l;(void)em;(void)co;(void)oe;(void)cf;(void)cc;(void)e;(void)ec;
    g_upload_calls++;
    return ALICE_SYNC_OK;
}
AliceSyncResult alice_sync_delete(AliceSyncSession *s, const char *p, AliceSyncCancelFn cf, void *cc, char *e, size_t ec) {
    (void)s;(void)p;(void)cf;(void)cc;(void)e;(void)ec;
    g_delete_calls++;
    return ALICE_SYNC_OK;
}

#define _JNI_H_
#include "sync_jni.c"

int main(void) {
    JNIEnv env = &g_vtable;
    MockObjArray err_out = { .len = 1 };

    /* 1. Exact open error codes forwarded without fragile substring heuristics */
    g_stub_open_rc = ALICE_SYNC_ERR_AUTH;
    g_stub_open_err = "SMB connect failed: STATUS_LOGON_FAILURE";
    assert(Java_io_github_kichikuou_xsystem4_NativeSyncClient_nativeOpenSession(
        &env, NULL, 1, NULL, NULL, NULL, NULL, NULL, NULL, JNI_FALSE, 1000, &err_out) == 0);
    assert(strncmp(err_out.items[0]->utf8, "-3:", 3) == 0);

    g_stub_open_rc = ALICE_SYNC_ERR_HOST_KEY;
    g_stub_open_err = "SSH host key changed";
    assert(Java_io_github_kichikuou_xsystem4_NativeSyncClient_nativeOpenSession(
        &env, NULL, 2, NULL, NULL, NULL, NULL, NULL, NULL, JNI_FALSE, 1000, &err_out) == 0);
    assert(strncmp(err_out.items[0]->utf8, "-9:", 3) == 0);

    g_stub_open_rc = ALICE_SYNC_ERR_CANCELLED;
    g_stub_open_err = "Sync cancelled";
    assert(Java_io_github_kichikuou_xsystem4_NativeSyncClient_nativeOpenSession(
        &env, NULL, 2, NULL, NULL, NULL, NULL, NULL, NULL, JNI_FALSE, 1000, &err_out) == 0);
    assert(strncmp(err_out.items[0]->utf8, "-6:", 3) == 0);

    /* Open a live handle for subsequent checks */
    g_stub_open_rc = ALICE_SYNC_OK;
    jlong handle = Java_io_github_kichikuou_xsystem4_NativeSyncClient_nativeOpenSession(
        &env, NULL, 1, NULL, NULL, NULL, NULL, NULL, NULL, JNI_FALSE, 1000, &err_out);
    assert(handle != 0);

    /* 2. nativeDownload OOM in NewByteArray clears pending exception cleanly */
    memset(&g_env, 0, sizeof(g_env));
    g_env.fail_new_byte_array = true;
    assert(Java_io_github_kichikuou_xsystem4_NativeSyncClient_nativeDownload(&env, NULL, handle, NULL, &err_out) == NULL);
    assert(!g_env.exception_pending);
    assert(strncmp(err_out.items[0]->utf8, "-8:", 3) == 0);

    /* 3. nativeListDir rejects list.count overflow without allocating */
    memset(&g_env, 0, sizeof(g_env));
    g_stub_list_count = (size_t)INT32_MAX / 6u + 1u;
    assert(Java_io_github_kichikuou_xsystem4_NativeSyncClient_nativeListDir(&env, NULL, handle, NULL, NULL, &err_out) == NULL);
    assert(strstr(err_out.items[0]->utf8, "too large") != NULL);

    /* 4. nativeListDir OOM in NewObjectArray & NewString clears exception cleanly */
    memset(&g_env, 0, sizeof(g_env));
    g_stub_list_count = 1;
    g_env.fail_new_object_array = true;
    assert(Java_io_github_kichikuou_xsystem4_NativeSyncClient_nativeListDir(&env, NULL, handle, NULL, NULL, &err_out) == NULL);
    assert(!g_env.exception_pending);

    memset(&g_env, 0, sizeof(g_env));
    g_stub_list_count = 1;
    g_env.fail_new_string_at = 2;
    assert(Java_io_github_kichikuou_xsystem4_NativeSyncClient_nativeListDir(&env, NULL, handle, NULL, NULL, &err_out) == NULL);
    assert(!g_env.exception_pending);

    /* 5. nativeUpload OOM in GetByteArrayElements clears exception cleanly */
    memset(&g_env, 0, sizeof(g_env));
    g_env.fail_get_byte_array_elements = true;
    MockByteArray upload_arr = { .len = 4, .data = {1, 2, 3, 4} };
    assert(Java_io_github_kichikuou_xsystem4_NativeSyncClient_nativeUpload(
        &env, NULL, handle, NULL, &upload_arr, NULL, JNI_FALSE, NULL, &err_out) == ALICE_SYNC_ERR_IO);
    assert(!g_env.exception_pending);

    /* 6. GetStringChars failures abort operations instead of silently using empty strings */
    MockString path_str = { .utf8 = "slot01.asd", .utf16 = {'s','l','o','t','0','1','.','a','s','d'}, .len = 10 };
    MockString meta_str = { .utf8 = "m:1700000000:4", .utf16 = {'m',':','1'}, .len = 3 };

    /* 6a. nativeUpload fails when expected_meta_tag conversion fails (no unguarded overwrite) */
    memset(&g_env, 0, sizeof(g_env));
    g_upload_calls = 0;
    g_env.fail_get_string_chars_at = 2; /* rel_path succeeds, expected_meta_tag fails */
    assert(Java_io_github_kichikuou_xsystem4_NativeSyncClient_nativeUpload(
        &env, NULL, handle, &path_str, &upload_arr, &meta_str, JNI_FALSE, NULL, &err_out) == ALICE_SYNC_ERR_IO);
    assert(!g_env.exception_pending);
    assert(g_upload_calls == 0);
    assert(strncmp(err_out.items[0]->utf8, "-8:", 3) == 0);

    /* 6b. nativeDelete fails when rel_path conversion fails (no empty-path delete) */
    memset(&g_env, 0, sizeof(g_env));
    g_delete_calls = 0;
    g_env.fail_get_string_chars_at = 1;
    MockString *del_err = (MockString *)Java_io_github_kichikuou_xsystem4_NativeSyncClient_nativeDelete(
        &env, NULL, handle, &path_str);
    assert(del_err != NULL);
    assert(strncmp(del_err->utf8, "-8:", 3) == 0);
    free(del_err);
    assert(!g_env.exception_pending);
    assert(g_delete_calls == 0);

    /* 6c. nativeEnsureDir / nativeDownload / nativeListDir / nativeOpenSession / nativeSetKnownHostsFile abort */
    memset(&g_env, 0, sizeof(g_env));
    g_ensure_dir_calls = 0;
    g_env.fail_get_string_chars_at = 1;
    MockString *dir_err = (MockString *)Java_io_github_kichikuou_xsystem4_NativeSyncClient_nativeEnsureDir(
        &env, NULL, handle, &path_str);
    assert(dir_err != NULL && strncmp(dir_err->utf8, "-8:", 3) == 0);
    free(dir_err);
    assert(!g_env.exception_pending && g_ensure_dir_calls == 0);

    memset(&g_env, 0, sizeof(g_env));
    g_download_calls = 0;
    g_env.fail_get_string_chars_at = 1;
    assert(Java_io_github_kichikuou_xsystem4_NativeSyncClient_nativeDownload(
        &env, NULL, handle, &path_str, &err_out) == NULL);
    assert(!g_env.exception_pending && g_download_calls == 0);

    memset(&g_env, 0, sizeof(g_env));
    g_list_dir_calls = 0;
    g_env.fail_get_string_chars_at = 1;
    assert(Java_io_github_kichikuou_xsystem4_NativeSyncClient_nativeListDir(
        &env, NULL, handle, &path_str, NULL, &err_out) == NULL);
    assert(!g_env.exception_pending && g_list_dir_calls == 0);

    memset(&g_env, 0, sizeof(g_env));
    g_known_hosts_calls = 0;
    g_env.fail_get_string_chars_at = 1;
    Java_io_github_kichikuou_xsystem4_NativeSyncClient_nativeSetKnownHostsFile(&env, NULL, &path_str);
    assert(!g_env.exception_pending && g_known_hosts_calls == 0);

    memset(&g_env, 0, sizeof(g_env));
    g_stub_open_rc = ALICE_SYNC_OK;
    g_env.fail_get_string_chars_at = 1;
    assert(Java_io_github_kichikuou_xsystem4_NativeSyncClient_nativeOpenSession(
        &env, NULL, 1, &path_str, NULL, NULL, NULL, NULL, NULL, JNI_FALSE, 1000, &err_out) == 0);
    assert(!g_env.exception_pending && strncmp(err_out.items[0]->utf8, "-8:", 3) == 0);

    Java_io_github_kichikuou_xsystem4_NativeSyncClient_nativeCloseSession(&env, NULL, handle);
    return 0;
}
"""
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            # Shadow <jni.h> with an empty header because harness defines JNI types directly
            (tmp / "jni.h").write_text("/* mock jni.h */\n", encoding="utf-8")
            src = tmp / "sync_jni_mock_test.c"
            exe = tmp / "sync_jni_mock_test"
            src.write_text(harness, encoding="utf-8")
            subprocess.run(
                ["cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror",
                 f"-I{tmp}", f"-I{SYNC_DIR}", f"-I{REPO_ROOT / 'sync_jni'}",
                 str(src), "-o", str(exe)],
                check=True,
            )
            res = subprocess.run([str(exe)], capture_output=True, text=True, timeout=30)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)


if __name__ == "__main__":
    unittest.main()
