"""The web admin panel, through HTTP, on a real server process: py tests/test_admin.py"""
import http.client, json, os, re, subprocess, sys, tempfile, threading, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, ROOT)
import mpnet
bad = 0
def check(what, ok, info=''):
    global bad
    print(('  ok   ' if ok else '  FAIL ') + what + ('' if ok else '   ' + repr(info)[:400])); bad += not ok

data = tempfile.mkdtemp(); PW = 'correct horse'
def start(*extra):
    p = subprocess.Popen([sys.executable, os.path.join(ROOT, 'funkeyserver.py'), '--data', data, '--port', '0', '--bind', '127.0.0.1', '--no-discovery', '--no-console', '--admin-port', '0', *extra], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    out = []; threading.Thread(target=lambda: [out.append(l) for l in p.stdout], daemon=True).start()
    end = time.time() + 15
    while time.time() < end and 'Admin panel' not in ''.join(out): time.sleep(0.05)
    time.sleep(0.2); t = ''.join(out)
    return p, int(re.search(r'port (\d+)', t).group(1)), int(re.search(r'http://127.0.0.1:(\d+)', t).group(1)), out
cookie = ''
def call(method, path, body=None, headers=None, own=True):
    global cookie
    c = http.client.HTTPConnection('127.0.0.1', admin, timeout=5); h = {'Cookie': cookie} if cookie else {}
    if own and method == 'POST': h['X-Funkey-Admin'] = '1'
    h.update(headers or {}); c.request(method, path, json.dumps(body) if body is not None else None, h); r = c.getresponse(); d = r.read()
    if r.getheader('Set-Cookie'): cookie = r.getheader('Set-Cookie').split(';')[0]
    c.close()
    try: return r.status, json.loads(d)
    except ValueError: return r.status, d.decode()
def post(action, /, **b): return call('POST', '/api/' + action, b)
class Player:
    def __init__(self, *msgs):
        self.s, _ = mpnet.connect('127.0.0.1', port)
        for m in msgs: self.s.sendall(m.encode() + b'\0')
        time.sleep(0.3)
    def closed(self):
        self.s.settimeout(2)
        try:
            while self.s.recv(4096): pass
            return True
        except TimeoutError: return False
        except OSError: return True

p, port, admin, out = start(); first = re.search(r'Admin password: (\S+)', ''.join(out))
check('a password is made at the first start', first)
p.terminate(); p.wait(10)
check('it is not kept in clear', first.group(1) not in open(os.path.join(data, 'server.json')).read())
p, port, admin, out = start('--admin-password', PW); check('--admin-password, nothing shown', 'Admin password' not in ''.join(out))
try:
    s, page = call('GET', '/'); check('page', s == 200 and '<title>FunkeyServer' in page and '%NONCE%' not in page)
    check('nothing without login', call('GET', '/api/state')[0] == 401 and post('stop')[0] == 401 and post('settings')[0] == 401)
    check('another site cannot post', call('POST', '/api/login', {'password': PW}, own=False)[0] == 403)
    check('another host name is refused', call('GET', '/', headers={'Host': 'evil.example:80'})[0] == 403)
    check('wrong password', post('login', password='nope')[0] == 400); check('login', post('login', password=PW)[0] == 200)
    a = Player('<u_reg l="Alice" p="pw" sq="q" a="a"/>', '<a_lru n="Alice" p="pw"/>'); g = Player('<a_lru n="Leo" p="local"/>')
    a.s.sendall(b'<jn c="0" pr=""/>1|1|9|0#\0'); time.sleep(0.3); s, st = call('GET', '/api/state'); names = {x['name']: x for x in st['players']}
    check('players', set(names) == {'Alice', 'Leo'} and names['Leo']['guest'] and names['Alice']['at'] == 'Sushi Showdown', st['players'])
    check('accounts, without passwords', [x['name'] for x in st['accounts']] == ['Alice'] and 'pbkdf2' not in json.dumps(st))
    check('log', any('Alice' in l[1] for l in st['log']) and not call('GET', '/api/state?since=%d' % st['log'][-1][0])[1]['log'])
    uid = st["accounts"][0].get("uid") or st["accounts"][0]["id"]
    a.s.settimeout(3); post('gift', to=uid, coins=50, items=[['61d', 2]], text='Hi'); buf = b''
    a.s.sendall(b'<gvhi/>0|0|13|0#\0')
    try:
        while b'<gv ' not in buf: buf += a.s.recv(4096)
    except OSError: pass
    check('a gift reaches the player', b'c="50"' in buf and b'61d' in buf, buf); check('a gift of nothing is refused', post('gift', to=uid)[0] == 400)
    check('kick', post('kick', id=names['Leo']['id'])[0] == 200 and g.closed()); check('kick somebody who left', post('kick', id=names['Leo']['id'])[0] == 400)
    good = {'name': 'Home <b>', 'motd': 'Hi', 'max_players': 12, 'allow_guests': False, 'whitelist': False}
    check('settings', post('settings', password='door', **good)[0] == 200)
    check('they apply at once', mpnet.connect('127.0.0.1', port, query=True)[1]['name'] == 'Home <b>')
    try: mpnet.connect('127.0.0.1', port, 'x'); ok = False
    except mpnet.JoinError as e: ok = e.reason == 'password'
    check('password to join', ok); post('settings', clear_password=True, **good)
    x = Player('<a_lru n="Zed" p="local"/>', '<jn c="0" pr=""/>1|1|5|0#'); st2 = call('GET', '/api/state')[1]; check('a refused guest cannot play either', 'Rainbow Shootout' not in str(st2['rooms']), st2['rooms']); x.s.close()
    for w in ({'max_players': 0}, {'max_players': '9'}, {'max_players': True}, {'name': ''}, {'name': 'x' * 41}, {'whitelist': 1}, {'motd': 5}): check('refused: %s' % w, post('settings', **{**good, **w})[0] == 400)
    check('game value', post('game', id='9', values={'TURN': 35, 'MISSES': 2})[0] == 200 and post('game', id='9', values={'TURN': 3})[0] == 400 and post('game', id='2', values={})[0] == 400 and post('game', id=[], values={})[0] == 400)
    uid = st["accounts"][0].get("uid") or st["accounts"][0]["id"]
    check('new password of an account', post('account_password', id=uid, password='new')[0] == 200); a.s.close(); time.sleep(0.3)
    a = Player('<a_lru n="Alice" p="new"/>'); check('the player logs in with it', 'Alice' in [x['name'] for x in call('GET', '/api/state')[1]['players']])
    d = os.path.join(data, 'profiles', 'alice'); os.makedirs(d, exist_ok=True); keep = os.path.join(data, 'profiles', 'bob'); os.makedirs(keep, exist_ok=True)
    check('delete an account', post('account_delete', id=uid)[0] == 200 and a.closed() and not os.path.exists(d) and os.path.exists(keep) and not call('GET', '/api/state')[1]['accounts'])
    check('the bot cannot be deleted', post('account_delete', id='1000')[0] == 400)
    post('ban', who='Troll'); post('ban', who='203.0.113.9'); post('allow', who='Zoe'); st = call('GET', '/api/state')[1]
    check('bans, allowed names', st['banned_names'] == ['Troll'] and st['banned_ips'] == ['203.0.113.9'] and st['allowed'] == ['Zoe'])
    post('unban', who='troll'); post('disallow', who='zoe'); st = call('GET', '/api/state')[1]; check('and back', not st['banned_names'] and not st['allowed'])
    check('no shared game yet, unknown number', call('GET', '/api/state')[1]['levels'] == [] and post('dellevel', id='7')[0] == 400 and post('dellevel', id=7)[0] == 400)
    check('unknown action, bad body, too large', post('nothing')[0] == 404 and call('POST', '/api/kick', [1])[0] == 400 and call('POST', '/api/kick', {'id': 'x' * 70000})[0] == 413)
    old = cookie; check('logout', post('logout')[0] == 200 and call('GET', '/api/state', headers={'Cookie': old})[0] == 401)
    for _ in range(6): r = post('login', password='guess')
    check('guessing is slowed down', 'minute' in r[1]['error'] and post('login', password=PW)[0] == 400)
finally: p.terminate(); p.wait(10)
p, port, admin, out = start(); cookie = ''; post('login', password=PW); s, st = call('GET', '/api/state')
check('values and password are kept after a restart', s == 200 and [v['value'] for g in st['games'] if g['id'] == '9' for v in g['values']] == [35, 2], st)
post('stop')
try: p.wait(10); ok = True
except subprocess.TimeoutExpired: ok = False; p.kill()
check('stop', ok)
print('ALL OK' if not bad else '%d FAILED' % bad); sys.exit(bool(bad))
