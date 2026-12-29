"""
StockBot's page, served by this computer to this computer only.

The page can change what the owner says they own, so the server is strict about who
it listens to: nobody outside this computer can reach it, it only answers requests
that call it by its own name, only its own page may use ``/api``, and no file outside
``web/static`` can be read through it. It needs nothing but Python itself.

    serve()    open the page and keep it running until Ctrl+C
    start()    the same server without a browser; the tests use it too
"""

from __future__ import annotations

import contextlib
import gzip
import hashlib
import http.client
import json
import os
import socket
import socketserver
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, unquote

from core import paths
from web import api

HOST = "127.0.0.1"
PORT = 8787
_PORTS_TO_TRY = 20
_MAX_BODY = 64 * 1024
_ZIP_FROM = 2 * 1024

_JSON = "application/json; charset=utf-8"
_HTML = "text/html; charset=utf-8"
# Written out because the system's own list differs from computer to computer, and a
# browser refuses to run a script that arrives under the wrong name.
_KINDS = {
    ".html": _HTML,
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".json": _JSON,
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
}
_ZIPPABLE = {_KINDS[k] for k in (".html", ".css", ".js", ".json", ".svg")}

_SAFETY = {
    "Content-Security-Policy": (
        "default-src 'self'; style-src 'self' https://fonts.googleapis.com; "
        "font-src https://fonts.gstatic.com; img-src 'self' data:; connect-src 'self'; "
        "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Resource-Policy": "same-origin",
}

_NO_PAGE = (
    '<!doctype html><html lang="en"><meta charset="utf-8"><title>StockBot</title>'
    '<p>There is no such page here. <a href="/">Open StockBot</a></p></html>'
).encode()


def static_folder() -> str:
    return os.path.join(paths.ROOT, "web", "static")


def _name() -> str:
    """How this server introduces itself. It includes the folder it works for, so a
    copy of StockBot with other data is not mistaken for this one."""
    home = f"{paths.ROOT}|{paths.data()}".encode()
    return f"StockBot/{hashlib.sha256(home).hexdigest()[:12]}"


# ── answering one request ────────────────────────────────────────────────────
class _Refused(Exception):
    def __init__(self, status: int, sentence: str):
        super().__init__(sentence)
        self.status = status


class _Handler(BaseHTTPRequestHandler):
    timeout = 30                       # seconds a silent connection may stay open
    disable_nagle_algorithm = True     # headers and page go out without waiting
    _body_read = False

    def do_GET(self) -> None:
        try:
            answer = self._answer()
        except _Refused as no:
            answer = no.status, _JSON, _as_json({"error": str(no)})
        except (ConnectionError, TimeoutError):
            raise                      # the browser went away: nobody to answer
        except Exception:
            api.log_problem(f"{self.command} {self.path.partition('?')[0]!r}")
            answer = 500, _JSON, _as_json({"error": (
                "Something went wrong inside StockBot. Try again. If it keeps happening, "
                "the details are in the file data/run/web.log.")})
        self._send(*answer)

    do_HEAD = do_POST = do_GET

    def _answer(self) -> tuple[int, str, bytes]:
        """Status, kind and content of the answer."""
        host = self._check_host()
        path, _, query = self.path.partition("?")
        try:
            path = unquote(path, errors="strict")
        except UnicodeDecodeError:
            raise _Refused(400, "That address cannot be read.") from None
        if path.startswith("/api/"):
            self._check_page(host)
            sent = self._sent_json() if self.command == "POST" else _sent_query(query)
            status, body = api.answer(self.command, path.removeprefix("/api/"), sent)
            return status, _JSON, _as_json(body)
        if self.command == "POST":
            raise _Refused(405, "Nothing can be sent to this address.")
        return _static(path)

    # ── who is asking ──
    def _check_host(self) -> str:
        """Refuse requests that reached this computer under another name. A bad website
        can point its own name at this computer, and would then pass for our page."""
        hosts = [h.lower() for h in self.headers.get_all("Host", [])]
        port = self.server.server_port
        if len(hosts) != 1 or hosts[0] not in (f"{HOST}:{port}", f"localhost:{port}"):
            raise _Refused(403, f"StockBot only answers on this computer, at http://{HOST}:{port}")
        if not self.path.startswith("/"):
            raise _Refused(400, "That address cannot be read.")
        return hosts[0]

    def _check_page(self, host: str) -> None:
        """Only StockBot's own page may use /api. Other pages open in the same browser
        can send requests here too; browsers say where a request comes from."""
        origins = self.headers.get_all("Origin", [])
        from_where = self.headers.get("Sec-Fetch-Site", "none")
        if any(o.lower() != f"http://{host}" for o in origins) or from_where not in ("same-origin", "none"):
            raise _Refused(403, "Only StockBot's own page may do that.")

    # ── what was sent ──
    def _sent_json(self) -> dict:
        if self.headers.get("X-StockBot") != "1":
            raise _Refused(403, "Only StockBot's own page may do that.")
        if self.headers.get_content_type() != "application/json":
            raise _Refused(415, "StockBot only understands requests written as JSON.")
        try:
            sent = json.loads(self._body().decode("utf-8"), parse_constant=_not_a_number)
        except (ValueError, RecursionError):
            sent = None
        if not isinstance(sent, dict):
            raise _Refused(400, "StockBot could not read what the page sent. Load the page again and retry.")
        return sent

    def _body(self) -> bytes:
        sizes = set(self.headers.get_all("Content-Length", []))
        if self.headers.get("Transfer-Encoding") or not sizes:
            raise _Refused(411, "The request does not say how long it is.")
        size = sizes.pop()
        if sizes or not (size.isascii() and size.isdecimal()):
            raise _Refused(400, "The request does not say how long it is.")
        if len(size) > 9 or int(size) > _MAX_BODY:
            raise _Refused(413, "That is too much text. Make it shorter and try again.")
        body = self.rfile.read(int(size))
        if len(body) < int(size):
            raise ConnectionError("the browser stopped halfway")
        self._body_read = True
        return body

    # ── sending the answer ──
    def _send(self, status: int, kind: str, body: bytes) -> None:
        headers = getattr(self, "headers", None) or {}
        zipped = len(body) > _ZIP_FROM and kind in _ZIPPABLE and _takes_gzip(headers.get("Accept-Encoding", ""))
        if zipped:
            body = gzip.compress(body, compresslevel=5, mtime=0)
        self.send_response(status)
        for name, value in _SAFETY.items():
            self.send_header(name, value)
        self.send_header("Cache-Control", "no-store" if kind == _JSON or status != 200 else "no-cache")
        self.send_header("Vary", "Accept-Encoding")
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        if zipped:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)
        if not self._body_read and (not headers or headers.get("Transfer-Encoding")
                                    or headers.get("Content-Length", "0") != "0"):
            self._let_it_finish()

    def _let_it_finish(self) -> None:
        """Read, for a moment, what is still being sent. Hanging up on a browser that is
        still talking makes it lose the answer it was just given."""
        until = time.monotonic() + 3
        with contextlib.suppress(OSError):
            self.connection.shutdown(socket.SHUT_WR)
            self.connection.settimeout(1)
            while time.monotonic() < until and self.rfile.read1(_MAX_BODY):
                pass

    def send_error(self, code, message=None, explain=None) -> None:
        """Python's own refusals (an unreadable request, an unknown method) in our form."""
        self._send(int(code), _JSON, _as_json({"error": "StockBot does not understand that request."}))

    def version_string(self) -> str:
        return _name()

    def log_message(self, format, *args) -> None:
        """The Terminal shows results. A line for every request would bury them."""


def _as_json(body) -> bytes:
    text = json.dumps(paths.plain(body), ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return text.encode("utf-8", "replace")


def _not_a_number(text: str):
    raise ValueError(f"{text} is not a number")


def _sent_query(query: str) -> dict:
    try:
        return dict(parse_qsl(query, keep_blank_values=True, max_num_fields=20))
    except ValueError:
        raise _Refused(400, "That address cannot be read.") from None


def _takes_gzip(accepts: str) -> bool:
    for part in accepts.lower().split(","):
        name, _, wish = part.replace(" ", "").partition(";")
        if name == "gzip":
            return wish not in ("q=0", "q=0.0", "q=0.00", "q=0.000")
    return False


def _static(path: str) -> tuple[int, str, bytes]:
    """One file of the page. A file that is hidden, of an unknown kind, or outside the
    folder (also through a link) is treated as not there."""
    names = "index.html" if path == "/" else path.removeprefix("/")
    kind = _KINDS.get(os.path.splitext(names)[1].lower())
    folder = os.path.realpath(static_folder())
    odd = any(not n or n.startswith(".") or set(n) & set('\\:\0') for n in names.split("/"))
    if kind and not odd:
        file = os.path.realpath(os.path.join(folder, *names.split("/")))
        if os.path.commonpath([folder, file]) == folder and os.path.isfile(file):
            with open(file, "rb") as f:
                return 200, kind, f.read()
    return 404, _HTML, _NO_PAGE


# ── starting and stopping ────────────────────────────────────────────────────
class _Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128           # a page asks for many files at once

    def server_bind(self) -> None:
        """Without the usual look-up of this computer's name, which can take seconds."""
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def handle_error(self, request, client_address) -> None:
        """A line that broke (an OSError here) is normal: someone closed a tab halfway
        through an answer. Nothing goes to the Terminal either way."""
        if not isinstance(sys.exc_info()[1], OSError):
            api.log_problem("answering a request")


def start(port: int = 0) -> tuple[ThreadingHTTPServer, str]:
    """Start answering in the background. Port 0 means any free one.

    Raises OSError when the port is taken. Stop it with ``server.shutdown()`` and
    ``server.server_close()``.
    """
    server = _Server((HOST, port), _Handler)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1},
                     name="stockbot-page", daemon=True).start()
    return server, f"http://{HOST}:{server.server_port}"


def serve(port: int = PORT, open_browser: bool = True, say=print) -> None:
    """Open the page and keep it running until Ctrl+C.

    If this StockBot already has a page open, that one is shown instead: two servers
    could overwrite each other's changes to the owner's stocks. If another program
    uses the port, the next free one is taken. ``say`` gets the few lines for the
    Terminal, including the page's address.
    """
    ports = range(port, port + _PORTS_TO_TRY) if port else [0]
    already = next((p for p in ports if _is_this_stockbot(p)), None)
    if already:
        url = f"http://{HOST}:{already}"
        say(f"StockBot is already open at {url}")
        if open_browser:
            _show(url, say)
        return

    server, url = _start_on_first_free(ports)
    say(f"StockBot is open at {url}   Press Ctrl+C here to close it.")
    try:
        if open_browser:
            _show(url, say)
        _wait_for_ctrl_c()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()
        _finish_work(say)
    say("StockBot is closed.")


def _wait_for_ctrl_c() -> None:
    while True:
        time.sleep(3600)


def _finish_work(say) -> None:
    """Wait for what is still being saved, and for an update that was started from the page."""
    work = threading.Thread(target=api.close, daemon=True)
    with contextlib.suppress(KeyboardInterrupt):
        work.start()
        work.join(1)
        if work.is_alive():
            say("Finishing the update with what it has read so far. Ctrl+C again skips that.")
            work.join()


def _start_on_first_free(ports) -> tuple[ThreadingHTTPServer, str]:
    for port in ports:
        # A program that listens on every address of this computer does not stop us from
        # taking its port, so ask first instead of relying on an error.
        if port and _answers(port):
            continue
        with contextlib.suppress(OSError):
            return start(port)
    return start(0)


def _answers(port: int) -> bool:
    try:
        socket.create_connection((HOST, port), timeout=1).close()
        return True
    except OSError:
        return False


def _is_this_stockbot(port: int) -> bool:
    ask = http.client.HTTPConnection(HOST, port, timeout=2)
    try:
        ask.request("HEAD", "/")
        return ask.getresponse().getheader("Server") == _name()
    except (OSError, http.client.HTTPException):
        return False
    finally:
        ask.close()


def _show(url: str, say) -> None:
    try:
        shown = webbrowser.open(url)
    except (webbrowser.Error, OSError):
        shown = False
    if not shown:
        say(f"Your browser did not open by itself. Type this address in it: {url}")


if __name__ == "__main__":
    serve()
