"""Server plugins: py tests/test_plugins.py   (starts funkeyserver.py with the example plugins plus some bad ones)"""
import json, os, re, socket, subprocess, sys, tempfile, threading, time, shutil
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

ok = fail = 0
def check(name, cond, extra=''):
    global ok, fail
    if cond: ok += 1; print('  ok  ', name)
    else: fail += 1; print('  FAIL', name, extra)

def recv_msgs(s, n=1, timeout=3.0):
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

def client(port, name):
    c = socket.create_connection(('127.0.0.1', port), timeout=5)
    c.sendall(b'<u_reg l="%s" p="pw" sq="q" a="a"/>\0' % name.encode()); recv_msgs(c)
    c.sendall(b'<a_lru n="%s" p="pw"/>\0' % name.encode()); m = recv_msgs(c)
    assert m and 'r="0"' in m[0], m
    return c

data = tempfile.mkdtemp(); bad = tempfile.mkdtemp()
open(os.path.join(bad, 'broken.py'), 'w').write('this is not python (\n')
open(os.path.join(bad, 'clash.py'), 'w').write("from fkplugins import Plugin\nclass Clash(Plugin):\n    id = '10'\n    tags = ('glb',)\n")
open(os.path.join(bad, 'noid.py'), 'w').write("from fkplugins import Plugin\nclass NoId(Plugin):\n    tags = ('x',)\n")
open(os.path.join(bad, 'crash.py'), 'w').write(
    "from fkplugins import Plugin\nclass Crash(Plugin):\n    id = '42'\n    tags = ('boom', 'ok')\n"
    "    def on_message(self, sess, tag, el, bid, raw):\n        if tag == 'boom': raise RuntimeError('oops')\n"
    "        self.api.reply(sess, bid, '<fine/>')\n    def on_login(self, sess): raise RuntimeError('login oops')\n")
p = subprocess.Popen([sys.executable, os.path.join(ROOT, 'funkeyserver.py'), '--data', data, '--port', '0', '--bind', '127.0.0.1', '--no-discovery', '--no-console',
                      '--plugins', os.path.join(ROOT, 'examples', 'plugins'), '--plugins', bad], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, cwd=data)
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
    log = ''.join(lines)
    print('loading')
    check('hello loaded', 'loaded Hello (id 40' in log, log)
    check('shout loaded', 'loaded Shout (id 41' in log, log)
    check('syntax error reported, server alive', 'cannot load broken.py' in log)
    check('id of a built-in plugin refused', 'id 10 of Clash is already used' in log)
    check('plugin without id refused', 'NoId has no numeric id' in log)
    a = client(port, 'Alice'); b = client(port, 'Bobby')
    print('messages')
    a.sendall(b'<hello/>1|0|40|7#\0'); m = recv_msgs(a)
    check('hello answered on the same channel', m and m[0].startswith('<h40_7>') and 'who="Alice"' in m[0] and 'n="1"' in m[0], m)
    a.sendall(b'<hello/>1|0|40|7#\0'); m = recv_msgs(a)
    check('state kept between messages', m and 'n="2"' in m[0] and 'online="2"' in m[0], m)
    a.sendall(b'<shout t="hi &amp; &lt;all&gt;"/>1|0|41|3#\0'); ma = recv_msgs(a); mb = recv_msgs(b)
    check('broadcast reaches everybody', ma and mb and '<h41_3>' in mb[0] and 'n="Alice"' in mb[0], (ma, mb))
    check('text escaped', mb and 't="hi &amp; &lt;all&gt;"' in mb[0], mb)
    print('isolation')
    b.sendall(b'<boom/>1|0|42|0#\0'); recv_msgs(b, timeout=0.5)
    b.sendall(b'<ok/>1|0|42|0#\0'); m = recv_msgs(b)
    check('a crashing plugin does not kill the connection', m and '<fine/>' in m[0], m)
    check('crash and failing on_login are logged', 'on_message failed' in ''.join(lines) and 'on_login failed' in ''.join(lines))
    b.sendall(b'<hello/>1|0|99|0#\0'); b.sendall(b'<glb/>1|0|10|#\0'); m = recv_msgs(b)
    check('unknown plugin ignored, built-ins still work', m and '<h10_0>' in m[0], m)
    print('storage')
    time.sleep(0.2)
    f = os.path.join(data, 'plugin_data', 'plugin_40.json')
    check('plugin data written', os.path.exists(f) and json.load(open(f)).get('Alice') == 2)
    a.close(); b.close()
finally:
    p.terminate()
    try: p.wait(5)
    except subprocess.TimeoutExpired: p.kill()
    shutil.rmtree(data, ignore_errors=True); shutil.rmtree(bad, ignore_errors=True)
print('\n%d passed, %d failed' % (ok, fail)); sys.exit(1 if fail else 0)
