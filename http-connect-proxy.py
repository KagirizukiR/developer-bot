#!/usr/bin/env python3
"""SSH ProxyCommand: tunnel through the HTTP egress proxy via CONNECT.

Reads proxy URL from HTTPS_PROXY/https_proxy env var.
Usage: ssh -o ProxyCommand="python3 http-connect-proxy.py %h %p" ...
"""

import base64
import os
import select
import socket
import sys
from urllib.parse import urlparse


def main():
    host, port = sys.argv[1], int(sys.argv[2])
    proxy_url = (
        os.environ.get("HTTPS_PROXY")
        or os.environ.get("https_proxy")
        or os.environ.get("ALL_PROXY")
        or os.environ.get("all_proxy")
    )
    if not proxy_url:
        print("no proxy env var set", file=sys.stderr)
        return 1
    parsed = urlparse(proxy_url)
    proxy_host = parsed.hostname
    proxy_port = parsed.port or 3128

    sock = socket.create_connection((proxy_host, proxy_port), timeout=30)
    headers = [f"CONNECT {host}:{port} HTTP/1.1", f"Host: {host}:{port}"]
    if parsed.username:
        userpass = f"{parsed.username}:{parsed.password or ''}"
        token = base64.b64encode(userpass.encode()).decode()
        headers.append(f"Proxy-Authorization: Basic {token}")
    request = ("\r\n".join(headers) + "\r\n\r\n").encode()
    sock.sendall(request)

    response = b""
    while b"\r\n\r\n" not in response:
        chunk = sock.recv(4096)
        if not chunk:
            print("proxy closed connection during CONNECT", file=sys.stderr)
            return 1
        response += chunk
    status_line = response.split(b"\r\n", 1)[0].decode(errors="replace")
    if " 200 " not in status_line and not status_line.endswith(" 200"):
        print(f"CONNECT failed: {status_line}", file=sys.stderr)
        return 1
    # Any bytes after the header belong to the tunnel already.
    leftover = response.split(b"\r\n\r\n", 1)[1]
    if leftover:
        sys.stdout.buffer.write(leftover)
        sys.stdout.buffer.flush()

    sock.setblocking(False)
    stdin = sys.stdin.buffer
    while True:
        rlist, _, _ = select.select([sock, stdin], [], [], 60)
        if not rlist:
            continue
        for src in rlist:
            if src is sock:
                data = sock.recv(65536)
                if not data:
                    return 0
                sys.stdout.buffer.write(data)
                sys.stdout.buffer.flush()
            else:
                data = stdin.read1(65536) if hasattr(stdin, "read1") else stdin.read(65536)
                if not data:
                    try:
                        sock.shutdown(socket.SHUT_WR)
                    except OSError:
                        pass
                    return 0
                sock.sendall(data)


if __name__ == "__main__":
    sys.exit(main())
