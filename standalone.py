"""FunkeyServer: one TCP port that understands every kind of client.

  * raw Arkone    the game's own XMLSocket (XML messages ended by a NUL byte): the real U.B. Funkeys client
                  redirected to this server, or any other project's client.
  * WebSocket     the same stream in binary frames: Ruffle / a browser build (ws://host:port/ws).
  * FKR1          the FunkeyReborn launcher's join handshake (password, server list, player limit), see mpnet.py.
  * policy file   Flash's <policy-file-request/> is answered, so the real Flash player can connect on any port.

The first bytes tell them apart.  Raw and WebSocket clients have no password step: the game's own account
login (a_lru) is the only gate; bans, the whitelist, the guest switch and the player limit still apply.
"""
import base64, hashlib, socket, struct, threading, time

import mpnet
from mpnet import NetServer

WS_GUID = b'258EAFA5-E914-47DA-95CA-C5AB0DC85B11'
POLICY = (b'<?xml version="1.0"?><!DOCTYPE cross-domain-policy SYSTEM "/xml/dtds/cross-domain-policy.dtd">'
          b'<cross-domain-policy><allow-access-from domain="*" to-ports="*"/></cross-domain-policy>\0')


def recv_exact(c, n):
    buf = b''
    while len(buf) < n:
        d = c.recv(n - len(buf))
        if not d: raise EOFError
        buf += d
    return buf


class WSConn:
    """minimal RFC 6455 server side: binary/text messages in and out, ping/pong, close"""
    def __init__(s, c): s.c = c; s.lock = threading.Lock()

    @staticmethod
    def handshake(c):
        head = b''
        while b'\r\n\r\n' not in head:
            d = c.recv(1024)
            if not d: raise EOFError
            head += d
            if len(head) > 8192: raise ValueError('header too long')
        key = ''
        for line in head.decode('latin-1').split('\r\n')[1:]:
            k, _, v = line.partition(':')
            if k.strip().lower() == 'sec-websocket-key': key = v.strip()
        if not key: c.sendall(b'HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\nConnection: close\r\n\r\n'); raise ValueError('not a websocket')
        acc = base64.b64encode(hashlib.sha1(key.encode() + WS_GUID).digest())
        c.sendall(b'HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ' + acc + b'\r\n\r\n')

    def send(s, data, op=2):
        n = len(data); hd = bytes([0x80 | op])
        hd += bytes([n]) if n < 126 else (b'\x7e' + struct.pack('>H', n) if n < 65536 else b'\x7f' + struct.pack('>Q', n))
        with s.lock: s.c.sendall(hd + data)

    def messages(s, limit=1 << 20):
        """yields the payload of every data message until the peer closes"""
        part = b''
        while True:
            b0, b1 = recv_exact(s.c, 2)
            op = b0 & 0x0F; fin = b0 & 0x80; n = b1 & 0x7F
            if n == 126: n = struct.unpack('>H', recv_exact(s.c, 2))[0]
            elif n == 127: n = struct.unpack('>Q', recv_exact(s.c, 8))[0]
            if n > limit: raise ValueError('frame too large')
            mask = recv_exact(s.c, 4) if b1 & 0x80 else None
            data = recv_exact(s.c, n) if n else b''
            if mask: data = bytes(b ^ mask[i & 3] for i, b in enumerate(data))
            if op == 8:
                try: s.send(data[:2], 8)
                except OSError: pass
                return
            if op == 9: s.send(data, 10); continue
            if op == 10: continue
            part += data
            if fin:
                yield part; part = b''
            elif len(part) > limit: raise ValueError('message too large')


class ArkServer(NetServer):
    """NetServer that also accepts raw Arkone and WebSocket clients on the same port"""

    def _client(s, c, addr):
        try:
            c.settimeout(8)
            first = c.recv(4, socket.MSG_PEEK)
            deadline = time.time() + 6
            while first and len(first) < 4 and first in (b'F', b'FK', b'FKR', b'G', b'GE', b'GET') and time.time() < deadline:
                time.sleep(0.05); first = c.recv(4, socket.MSG_PEEK)
        except OSError: first = b''
        if not first:
            try: c.close()
            except OSError: pass
            return
        if first.startswith(b'FKR1'): return NetServer._client(s, c, addr)        # FunkeyReborn launcher
        return s._open_client(c, addr, ws=first.startswith(b'GET '))

    def _open_client(s, c, addr, ws):
        ip = addr[0]; sess = None
        try:
            if ip in s.cfg['banned_ips']: s.log('refused (banned ip)', ip); return
            if s.remote_count() >= max(1, int(s.cfg['max_players'])): s.log('refused (server full)', ip); return
            if ws: WSConn.handshake(c)
            c.settimeout(None); c.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1); c.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            wl = threading.Lock(); w = WSConn(c) if ws else None
            def out(b):
                try:
                    if w: w.send(b)
                    else:
                        with wl: c.sendall(b)
                except OSError: pass
            sess = s.hub.new_session(out, '%s:%s' % addr[:2])
            sess.ip = ip; sess.since = time.time()
            sess.closer = lambda: c.shutdown(socket.SHUT_RDWR)
            with s.lock: s.conns[sess] = c
            s.log('connection from %s (%s)' % (ip, 'websocket' if ws else 'arkone'))
            chunks = w.messages() if w else iter(lambda: c.recv(8192), b'')
            for d in chunks:
                if d.startswith(b'<policy-file-request/>'): out(POLICY); continue
                sess.feed(d)
                if len(sess.buf) > mpnet.MAX_BUFFER: s.log('dropped %s (oversized message)' % ip); break
        except (EOFError, ValueError, OSError): pass
        finally:
            if sess is not None:
                with s.lock: s.conns.pop(sess, None)
                s.hub.drop(sess)
            try: c.close()
            except OSError: pass
