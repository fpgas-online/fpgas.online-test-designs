#!/usr/bin/env python3
"""A git smart-HTTP server for one bare repository that can stall, for testing scripts/uv_sync_retry.sh (#465).

    stalling_git_server.py REPO MODE PORT

MODE "once" holds the first request open and sends nothing (a fetch that makes no progress), then serves every
later request; "always" holds every request. Each request is printed, with STALLING or serving.

Standard library and the git command line only: `git upload-pack --stateless-rpc` answers the two requests of
git's smart-HTTP protocol (GET info/refs?service=git-upload-pack, then POST git-upload-pack).
"""

import http.server
import socketserver
import subprocess
import sys
import threading

REPO, MODE, PORT = sys.argv[1], sys.argv[2], int(sys.argv[3])
if MODE not in ("once", "always"):
    sys.exit(f"MODE must be once or always, not {MODE!r}")
_lock = threading.Lock()
_count = {"n": 0}


class Handler(http.server.BaseHTTPRequestHandler):
    def _stall_if_due(self):
        with _lock:
            _count["n"] += 1
            n = _count["n"]
        if MODE == "always" or n == 1:
            print(f"request {n}: {self.command} {self.path}: STALLING", flush=True)
            threading.Event().wait()  # hold the connection open and send nothing, until the process ends
        print(f"request {n}: {self.command} {self.path}: serving", flush=True)

    def _reply(self, content_type, body):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._stall_if_due()
        refs = subprocess.run(
            ["git", "upload-pack", "--stateless-rpc", "--advertise-refs", REPO], capture_output=True, check=True
        ).stdout
        head = b"# service=git-upload-pack\n"
        self._reply("application/x-git-upload-pack-advertisement", b"%04x" % (len(head) + 4) + head + b"0000" + refs)

    def do_POST(self):
        request = self.rfile.read(int(self.headers["Content-Length"]))
        pack = subprocess.run(
            ["git", "upload-pack", "--stateless-rpc", REPO], input=request, capture_output=True, check=True
        ).stdout
        self._reply("application/x-git-upload-pack-result", pack)


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


if __name__ == "__main__":
    Server(("127.0.0.1", PORT), Handler).serve_forever()
