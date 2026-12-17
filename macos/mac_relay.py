#!/usr/bin/env python3
"""
HTTP proxy relay for the macOS launcher.

The games' SWFs request absolute publisher URLs over HTTP:
    http://www.little-prince.com.hk/littleprince/amfservice/gateway.php
    http://www1.little-prince.com.hk/littleprince/amfservice/gateway.php
    http://horoscope.little-prince.com.hk/...

On Windows the launcher redirects those names in the hosts file and binds port 80,
which requires administrator rights. On macOS, Chromium is launched with
--proxy-server=http://127.0.0.1:<relay_port> so all publisher HTTP traffic arrives
here on an unprivileged localhost port — no /etc/hosts edits, no port 80, no sudo.
"""

import os
import socket
import sys
import threading

ONLINE_HOST = "www1.little-prince.com.hk"
LP4_HOST = "horoscope.little-prince.com.hk"
ONLINE_PREFIXES = ("/web", "/admin", "/play", "/LP/personal/", "/lp4/", "/swlp4/")

HOP_BY_HOP = (
    "connection",
    "keep-alive",
    "proxy-connection",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
)


def route(host, path, server_port, online_port):
    plain = (host or "").split(":")[0].strip().lower()
    if plain in (ONLINE_HOST, LP4_HOST) or any(path.startswith(p) for p in ONLINE_PREFIXES):
        return ("127.0.0.1", online_port), "online server"
    return ("127.0.0.1", server_port), "cd games server"


def origin_form(target):
    """Convert HTTP proxy absolute-URI request target into origin-form path."""
    low = target.lower()
    if low.startswith("http://"):
        rest = target[7:]
        return "/" + rest.split("/", 1)[1] if "/" in rest else "/"
    return target or "/"


def _read_headers(sock_file):
    line = sock_file.readline()
    if not line:
        return None
    parts = line.decode("latin-1", "replace").rstrip("\r\n").split()
    if len(parts) < 2:
        return None
    method, target = parts[0], parts[1]
    headers = []
    while True:
        raw = sock_file.readline()
        if not raw or raw in (b"\r\n", b"\n"):
            break
        text = raw.decode("latin-1", "replace").rstrip("\r\n")
        if ":" in text:
            name, _, value = text.partition(":")
            headers.append((name.strip(), value.strip()))
    return method, target, headers


def handle_connection(client, server_port, online_port, log_fn=None):
    try:
        client.settimeout(60)
        sock_file = client.makefile("rb")
        req = _read_headers(sock_file)
        if not req:
            return
        method, target, headers = req

        if method.upper() == "CONNECT":
            try:
                client.sendall(b"HTTP/1.1 501 Not Implemented\r\nConnection: close\r\nContent-Length: 0\r\n\r\n")
            except OSError:
                pass
            return

        path = origin_form(target)
        length = 0
        host = ""
        for name, value in headers:
            low = name.lower()
            if low == "content-length":
                try:
                    length = max(0, int(value))
                except ValueError:
                    length = 0
            elif low == "host" and not host:
                host = value

        if not host and target.lower().startswith("http://"):
            host = target[7:].split("/", 1)[0]

        body = sock_file.read(length) if length else b""
        dest, label = route(host, path, server_port, online_port)
        if log_fn and (method != "GET" or len(body) > 400):
            log_fn("[proxy] %s %s%s (%d B) -> %s" % (
                method, path[:70], (" [%s]" % host) if host else "", len(body), label))

        with socket.create_connection(dest, timeout=15) as up:
            up.settimeout(60)
            lines = ["%s %s HTTP/1.1" % (method, path)]
            sent_host = False
            for name, value in headers:
                low = name.lower()
                if low in HOP_BY_HOP:
                    continue
                if low == "host":
                    sent_host = True
                lines.append("%s: %s" % (name, value))
            if not sent_host:
                lines.append("Host: %s" % (host or ("%s:%d" % dest)))
            lines.append("Connection: close")
            head_bytes = ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1", "replace")
            up.sendall(head_bytes + body)
            while True:
                chunk = up.recv(65536)
                if not chunk:
                    break
                client.sendall(chunk)
    except Exception as exc:                                          # noqa: BLE001
        if log_fn:
            log_fn("[proxy] upstream error: %s" % exc)
        try:
            client.sendall(b"HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\nContent-Length: 0\r\n\r\n")
        except OSError:
            pass
    finally:
        try:
            client.close()
        except OSError:
            pass


class ProxyRelay:
    """In-process localhost HTTP proxy relay for macOS Flash Chromium."""

    def __init__(self, port=8900, server_port=8081, online_port=8080):
        self.port = port
        self.server_port = server_port
        self.online_port = online_port
        self.running = False
        self.last_error = ""
        self._sock = None
        self._thread = None
        self._handler = None

    def start(self, fallback_any_port=True):
        if self.running:
            return True
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("127.0.0.1", self.port))
        except OSError as exc:
            if not fallback_any_port:
                sock.close()
                self.last_error = str(exc)
                self.running = False
                return False
            try:
                sock.bind(("127.0.0.1", 0))
                self.port = sock.getsockname()[1]
            except OSError as exc2:
                sock.close()
                self.last_error = str(exc2)
                self.running = False
                return False
        sock.listen(64)
        self._sock = sock
        self.running = True
        self._thread = threading.Thread(target=self._accept_loop, args=(sock,), daemon=True)
        self._thread.start()
        return True

    def _accept_loop(self, sock):
        while self.running:
            try:
                client, _addr = sock.accept()
            except OSError:
                break
            threading.Thread(
                target=handle_connection,
                args=(client, self.server_port, self.online_port, self._handler),
                daemon=True,
            ).start()

    def stop(self):
        self.running = False
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    def probe(self):
        if not self.running:
            return False
        try:
            with socket.create_connection(("127.0.0.1", self.port), timeout=1.0):
                return True
        except OSError as exc:
            self.last_error = str(exc)
            return False


def main():
    listen_port = int(os.environ.get("LPR_RELAY_PORT", "8900"))
    server_port = int(os.environ.get("LPR_SERVER_PORT", "8081"))
    online_port = int(os.environ.get("LPR_ONLINE_PORT", "8080"))
    relay = ProxyRelay(port=listen_port, server_port=server_port, online_port=online_port)
    relay._handler = lambda msg: print(msg, flush=True)
    if not relay.start(fallback_any_port=False):
        print("[proxy] could not bind 127.0.0.1:%d: %s" % (listen_port, relay.last_error),
              file=sys.stderr)
        return 1
    print("[proxy] listening on 127.0.0.1:%d -> cd:%d / online:%d"
          % (listen_port, server_port, online_port), flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        relay.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
