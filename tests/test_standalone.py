"""Starts funkeyserver.py as a real process and talks to it the way each kind of client does: py tests/test_standalone.py"""
import base64, os, re, socket, struct, subprocess, sys, tempfile, time, shutil, threading
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import mpnet

ok = fail = 0
def check(name, cond, extra=''):
    global ok, fail
    if cond: ok += 1; print('  ok  ', name)
    else: fail += 1; print('  FAIL', name, extra)

def recv_msgs(s, n=1, timeout=3.0, buf=[b'']):
    out = []; end = time.time() + timeout; s.settimeout(0.3); b = b''
    while len(out) < n and time.time() < end:
        while b'\0' in b and len(out) < n:
            m, b = b.split(b'\0', 1); out.append(m.decode())
        if len(out) >= n: break
        try:
            d = s.recv(4096)
            if not d: break
            b += d
        except socket.timeout: pass
        except OSError: break
    return out

def ws_connect(port):
    s = socket.create_connection(('127.0.0.1', port), timeout=5)
    key = base64.b64encode(os.urandom(16)).decode()
    s.sendall(('GET /ws HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n' % key).encode())
    head = b''
    while b'\r\n\r\n' not in head: head += s.recv(1)
    return s, head

def ws_send(s, data):
    mask = os.urandom(4); n = len(data)
    hd = bytes([0x82]) + (bytes([0x80 | n]) if n < 126 else b'\xfe' + struct.pack('>H', n))
    s.sendall(hd + mask + bytes(b ^ mask[i & 3] for i, b in enumerate(data)))

def ws_recv(s, timeout=3.0):
    s.settimeout(timeout)
    b0, b1 = s.recv(2); n = b1 & 0x7F
    if n == 126: n = struct.unpack('>H', s.recv(2))[0]
    d = b''
    while len(d) < n: d += s.recv(n - len(d))
    return b0 & 0x0F, d

data = tempfile.mkdtemp()
p = subprocess.Popen([sys.executable, os.path.join(ROOT, 'funkeyserver.py'), '--data', data, '--port', '0', '--bind', '127.0.0.1', '--no-discovery', '--no-console', '--name', 'T', '--max-players', '3'],
                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
port = None; lines = []
def pump():
    for l in p.stdout: lines.append(l)
threading.Thread(target=pump, daemon=True).start()
end = time.time() + 15
while time.time() < end and port is None:
    for l in list(lines):
        m = re.search(r'Listening on port (\d+)', l)
        if m: port = int(m.group(1))
    time.sleep(0.1)
try:
    check('server starts', port is not None, lines)
    print('raw Arkone (the real game)')
    r = socket.create_connection(('127.0.0.1', port), timeout=5)
    r.sendall(b'<policy-file-request/>\0'); m = recv_msgs(r); check('policy file request answered', m and 'cross-domain-policy' in m[0], m)
    r.sendall(b'<u_reg l="RawKid" p="pw" sq="q" a="a"/>\0'); m = recv_msgs(r); check('register', m and 'r="0"' in m[0], m)
    r.sendall(b'<a_lru n="RawKid" p="pw"/>\0'); m = recv_msgs(r); check('login', m and '<a_lru r="0"' in m[0], m)
    r.sendall(b'<glb/>1|0|10|#\0'); m = recv_msgs(r); check('trunk answers', m and '<h10_0>' in m[0], m)
    print('WebSocket (Ruffle / browser)')
    w, head = ws_connect(port); check('upgrade accepted', b'101' in head and b'Sec-WebSocket-Accept' in head, head)
    ws_send(w, b'<a_lgu/>\0'); op, d = ws_recv(w); check('guest login over websocket', b'a_lgu' in d and b'r="0"' in d, d)
    ws_send(w, b'<u_gbl/>\0'); op, d = ws_recv(w); check('second message', b'u_gbl' in d, d)
    print('FunkeyReborn launcher handshake')
    sk, info = mpnet.connect('127.0.0.1', port, query=False); check('FKR1 join works', info['name'] == 'T', info); sk.close()
    print('limits')
    extra = []
    for _ in range(5):
        try: extra.append(socket.create_connection(('127.0.0.1', port), timeout=3)); extra[-1].sendall(b'<a_lgu/>\0'); time.sleep(0.15)
        except OSError: pass
    time.sleep(0.5)
    over = socket.create_connection(('127.0.0.1', port), timeout=3); over.settimeout(2); over.sendall(b'<a_lgu/>\0')
    try: gone = over.recv(10) == b''
    except socket.timeout: gone = False
    except OSError: gone = True
    check('player limit enforced for raw clients', gone)
    for x in extra: x.close()
    r.close(); w.close()
    print('data on disk')
    check('accounts saved', os.path.exists(os.path.join(data, 'users.json')) and 'pbkdf2$' in open(os.path.join(data, 'users.json')).read())
    check('server.json created', os.path.exists(os.path.join(data, 'server.json')))
finally:
    p.terminate()
    try: p.wait(5)
    except subprocess.TimeoutExpired: p.kill()
    shutil.rmtree(data, ignore_errors=True)
print('\n%d passed, %d failed' % (ok, fail)); sys.exit(1 if fail else 0)
