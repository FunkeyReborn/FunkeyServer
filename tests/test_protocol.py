"""Self test of the multiplayer server: py tests/test_protocol.py   (starts a throw-away server on free ports, no game needed)"""
import re, os, sys, socket, tempfile, time, json, shutil
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import mpserver, mpnet

ok = fail = 0
def check(name, cond, extra=''):
    global ok, fail
    if cond: ok += 1; print('  ok  ', name)
    else: fail += 1; print('  FAIL', name, extra)

class Client:
    def __init__(s, sock): s.s = sock; s.buf = b''; s.s.settimeout(2.5)
    def send(s, xml): s.s.sendall(xml.encode() + b'\0')
    def recv(s, n=1, timeout=2.5):
        out = []; end = time.time() + timeout
        while len(out) < n and time.time() < end:
            while b'\0' in s.buf and len(out) < n:
                m, s.buf = s.buf.split(b'\0', 1); out.append(m.decode())
            if len(out) >= n: break
            try:
                d = s.s.recv(4096)
                if not d: break
                s.buf += d
            except socket.timeout: break
            except OSError: break
        return out
    def closed(s, timeout=2.0):
        end = time.time() + timeout
        while time.time() < end:
            try:
                d = s.s.recv(4096)
                if d == b'': return True
            except socket.timeout: continue
            except OSError: return True
        return False

d = tempfile.mkdtemp()
logs = []
hub = mpserver.Hub(os.path.join(d, 'mp'), log=lambda *a: logs.append(' '.join(map(str, a))))
cfg = mpnet.ServerConfig(os.path.join(d, 'mp', 'server.json'))
cfg['port'] = 0; cfg['name'] = 'Test'; cfg['password'] = 'sesame'; cfg['max_players'] = 3
net = mpnet.NetServer(hub, cfg, log=lambda *a: logs.append(' '.join(map(str, a))), bind='127.0.0.1').start()
P = net.port
try:
    print('handshake')
    _, info = mpnet.connect('127.0.0.1', P, query=True)
    check('query answers without password', info['name'] == 'Test' and info['password'] is True and info['max'] == 3)
    try: mpnet.connect('127.0.0.1', P, 'nope'); check('wrong password refused', False)
    except mpnet.JoinError as e: check('wrong password refused', e.reason == 'password')
    r = socket.create_connection(('127.0.0.1', P)); r.sendall(b'GET / HTTP/1.1\r\n\r\n'); check('garbage refused', r.recv(64).startswith(b'ERR')); r.close()
    r = socket.create_connection(('127.0.0.1', P)); r.sendall(b'FKR1 {"v":99}\n'); check('protocol version refused', r.recv(64).startswith(b'ERR version')); r.close()

    print('accounts over the network')
    sa, _ = mpnet.connect('127.0.0.1', P, 'sesame'); A = Client(sa)
    sb, _ = mpnet.connect('127.0.0.1', P, 'sesame'); B = Client(sb)
    A.send('<u_reg l="Alice" p="pw" sq="q" a="a"/>'); check('register Alice', 'r="0"' in (A.recv() or [''])[0])
    B.send('<u_reg l="Alice" p="x" sq="q" a="a"/>'); check('same Funkey name refused', 'r="1"' in (B.recv() or [''])[0])
    B.send('<u_reg l="Bobby" p="pw" sq="q" a="a"/>'); check('register Bobby', 'r="0"' in (B.recv() or [''])[0])
    A.send('<a_lru n="Alice" p="pw"/>'); ra = A.recv(); check('login Alice', ra and 'r="0"' in ra[0], ra)
    A.send('<u_gbl/>'); A.recv()
    B.send('<a_lru n="Bobby" p="pw"/>'); B.recv()
    B.send('<u_abd n="Alice"/>'); rb = B.recv(); check('Bobby adds Alice', rb and 'r="0"' in rb[0], rb)
    ra = A.recv(); check('Alice is told', ra and 'u_abd' in ra[0], ra)
    B.send('<u_gbl/>'); bl = B.recv(); check('buddy list shows Alice online', bl and 'n="Alice"' in bl[0] and 'o="1"' in bl[0], bl)
    ra = A.recv(); check('Alice sees Bobby come online', ra and 'u_cos' in ra[0] and 'o="1"' in ra[0], ra)
    check('player list', sorted(p['name'] for p in net.players()) == ['Alice', 'Bobby'])
    c3, _ = mpnet.connect('127.0.0.1', P, 'sesame'); C = Client(c3)
    try: mpnet.connect('127.0.0.1', P, 'sesame'); check('server full', False)
    except mpnet.JoinError as e: check('server full', e.reason == 'full')
    C.s.close(); time.sleep(0.3)
    same = [mpnet.connect('127.0.0.1', P, 'sesame', ident='L1')[0] for _ in range(3)]
    try: mpnet.connect('127.0.0.1', P, 'sesame', ident='L2'); ok = False
    except mpnet.JoinError as e: ok = e.reason == 'full'
    check('the connections of one launcher are one player', ok)
    for x in same: x.close()
    time.sleep(0.3)

    print('admin')
    check('kick unknown', not net.kick('Nobody'))
    check('kick Bobby', net.kick('Bobby')); check('Bobby disconnected', B.closed())
    time.sleep(0.2); ra = A.recv(); check('Alice sees Bobby go offline', ra and 'o="0"' in ra[0], ra)
    check('player list updated', [p['name'] for p in net.players()] == ['Alice'])
    net.command('ban Bobby'); sb, _ = mpnet.connect('127.0.0.1', P, 'sesame'); B = Client(sb)
    B.send('<a_lru n="Bobby" p="pw"/>'); rb = B.recv(); check('banned name cannot log in', rb and 'r="5"' in rb[0], rb)
    net.command('unban Bobby'); B.send('<a_lru n="Bobby" p="pw"/>'); rb = B.recv(); check('unban works', rb and 'r="0"' in rb[0], rb)
    net.command('guests off'); G = Client(mpnet.connect('127.0.0.1', P, 'sesame')[0]); G.send('<a_lgu/>'); rg = G.recv(); check('guests off', rg and 'r="1"' in rg[0], rg)
    net.command('guests on'); G.send('<a_lgu/>'); rg = G.recv(); check('guests on', rg and 'r="0"' in rg[0], rg)
    net.command('whitelist add Alice'); net.command('whitelist on')
    G.s.close(); B.s.close(); C.s.close()
    sx, _ = mpnet.connect('127.0.0.1', P, 'sesame'); X = Client(sx); X.send('<a_lru n="Bobby" p="pw"/>'); rx = X.recv(); check('whitelist blocks others', rx and 'r="5"' in rx[0], rx)
    net.command('whitelist off')

    print('trunk shop (Angus Lab)')
    T = Client(mpnet.connect('127.0.0.1', P, 'sesame')[0])
    T.send('<a_lru n="Alice" p="pw"/>'); T.recv()          # Alice already online -> refused, use Bobby instead
    T.send('<a_lru n="Bobby" p="pw"/>'); rt = T.recv(); check('login for the shop', rt and 'r="0"' in rt[0], rt)
    def ask(x, n=1): T.send(x + '1|0|10|#'); return T.recv(n)
    r = ask('<glb/>'); check('loot balance', r and '<glb b="99999"' in r[0], r)
    r = ask('<gfl/>'); check('familiars list', r and r[0].count('<f ') == 23 and 'rid="80036a"' in r[0], r and r[0][:120])
    r = ask('<gil/>'); check('items list', r and r[0].count('<i ') == 491, r and r[0][:80])
    r = ask('<gml/>'); check('moods list', r and r[0].count('<m ') == 18)
    r = ask('<gjl/>'); check('jammer packs', r and r[0].count('<j ') == 6 and 'q="100"' in r[0])
    r = ask('<gcl/>'); check('cleaning stations', r and r[0].count('<c ') == 1)
    r = ask('<grl/>'); check('rooms list (empty)', r and '<grl/>' in r[0], r)
    r = ask('<gsl/>'); check('splash list', r and '<gsl/>' in r[0])
    r = ask('<bf id="2"/>'); check('buy familiar is free', r and '<bf id="2" b="99999"' in r[0], r)
    r = ask('<bj id="1"/>'); check('buy jammers', r and '<bj id="1"' in r[0], r)
    r = ask('<gutc/>'); check('transaction count', r and 'c="2"' in r[0], r)
    r = ask('<gut/>'); check('transaction list', r and r[0].count('<t ') == 2 and 'rid="80034a"' in r[0], r)
    r = ask('<asp id="80014a" p="3"/>'); check('asset param', r and '<asp/>' in r[0], r)
    r = ask('<gua/>'); check('jammers owned (5 bought, 3 used)', r and 'id="80014a" p="3" c="5"' in r[0], r)
    os.makedirs(os.path.join(d, 'mp', 'profiles', 'bobby'), exist_ok=True)
    open(os.path.join(d, 'mp', 'profiles', 'bobby', 'profile'), 'w').write('<profile sid="1"><trunk><familiars><f id="80002a" start="123" time="7200"/></familiars><moods><m id="80009a"/></moods></trunk></profile>')
    r = ask('<gua/>'); check('assets read from the profile', r and '<f id="80002a" p="123" c="120"' in r[0] and '<m id="80009a"' in r[0], r)
    T.s.close()

    print('reference-server extras')
    E = Client(mpnet.connect('127.0.0.1', P, 'sesame')[0]); E.send('<a_lru n="Bobby" p="pw"/>'); E.recv()
    A.send('<a_lru n="Alice" p="pw"/>') if False else None
    E.send('<u_cph ph="1"/>'); r = E.recv(); check('phone status', r and 'u_cph' in r[0] and 'ph="1"' in r[0], r)
    E.send('<u_spm m="hello" t="%s" f="x"/>' % [u for u in hub.users.values() if u['name'] == 'Alice'][0]['id']); r = E.recv(); check('private message ack', r and 'u_spm' in r[0] and 'r="0"' in r[0], r)
    ra = A.recv(12, timeout=1.0); check('friend receives the message', any('u_spm' in x and 'hello' in x for x in ra), ra)
    open(os.path.join(d, 'mp', 'profiles', 'bobby', 'profile'), 'w').write('<profile sid="1"><statistics><games><game id="5" count="7"/></games></statistics><menu><items><item id="1c" total="3" used="0"/></items></menu></profile>')
    E.send('<gls id="1"/>1|0|7|#'); r = E.recv(); check('leaderboard games', r and '<record id="5" sp="7"/>' in r[0], r)
    E.send('<gls id="2"/>1|0|7|#'); r = E.recv(); check('leaderboard items', r and '<record id="1c" c="3"/>' in r[0], r)
    E.send('<lp/>1|0|7|#'); r = E.recv(); check('load profile', r and r[0].startswith('<h7_0><profile') , r)
    E.s.close()

    print('passwords')
    check('stored hashed, not in clear', all(u['pw'].startswith('pbkdf2$') and 'pw' != u['pw'] for u in hub.users.values() if u['id'] != '1000' and u['pw']))
    check('old clear-text accounts still verify', mpserver.check_pw('secret', 'secret') and not mpserver.check_pw('secret', 'other'))
    check('hash check', mpserver.check_pw(mpserver.hash_pw('x'), 'x') and not mpserver.check_pw(mpserver.hash_pw('x'), 'y'))
    print('chat plugin (rooms)')
    A.recv(30, timeout=0.5)
    B = Client(mpnet.connect('127.0.0.1', P, 'sesame')[0]); B.send('<u_reg l="Carol" p="pw" sq="q" a="a"/>'); B.recv()
    B.send('<a_lru n="Carol" p="pw"/>'); B.recv(); B.send('<u_gbl/>'); B.recv(30, timeout=0.5); A.recv(30, timeout=0.5)
    R = '1|0|2|0|#'
    A.send('<jn t="2"><pr f="40001" dl="0| | "/></jn>' + R); r = A.recv(3)
    check('Alice joins lobby_2', r and '<h2_0><jn r="0" id="lobby_2"/>' in r[0] and '<pj><pr f="40001"' in r[1], r)
    B.send('<jn t="2"><pr f="40002" dl="0| | "/></jn>' + R); r = B.recv(4)
    check('Carol sees both players', r and sum(x.count('<pr ') for x in r) >= 4 and any('<on id=' in x for x in r), r)
    r = A.recv(3); check('Alice is told Carol arrived', any('<pj><pr f="40002"' in x for x in r) and any('<on id=' in x for x in r), r)
    A.recv(9, timeout=0.6); B.recv(9, timeout=0.6)      # late arrival messages (slow CI machines)
    A.send('<ms m="hello lobby"/>' + R); ra = A.recv(); rb = B.recv()
    check('message reaches everybody', ra and rb and 'n="Alice" m="hello lobby"' in ra[0] and 'n="Alice" m="hello lobby"' in rb[0], (ra, rb))
    B.send('<mv x="10" y="20"/>' + R); r = A.recv(); check('world sync relayed with sender id', r and '<mv x="10" y="20" id=' in r[0], r)
    check('sender does not get its own sync', not B.recv(1, timeout=0.4))
    A.send('<cp><pr f="40009" dl="1| | "/></cp>' + R); rb = B.recv(); ra = A.recv(); check('properties change broadcast (sender too)', rb and ra and 'f="40009"' in rb[0] and 'f="40009"' in ra[0], (ra, rb))
    A.send('<se><e a="1"/></se>' + R); rb = B.recv(); check('special event relayed', rb and '<se><e a="1"/></se>' in rb[0], rb)
    B.send('<lv/>' + R); r = A.recv(); check('leaving is announced', r and '<pd id=' in r[0], r)
    A.recv(5, timeout=0.4)
    A.send('<cr t="0"><pr f="40001" dl="0| | "/></cr>' + R); r = A.recv(); aid = hub.users and [u for u in hub.users.values() if u['name'] == 'Alice'][0]['id']
    check('Alice creates her crib', r and 'id="crib_%s"' % aid in r[0] and 'mx="6"' in r[0], r)
    B.send('<jn t="0" id="crib_%s"><pr f="40002" dl="0| | "/></jn>' % aid + R); r = B.recv(3); check('Carol visits the crib', r and 'r="0"' in r[0], r)
    A.recv(8, timeout=0.6)
    B.send('<ko u="%s"/>' % aid + R); check('a guest cannot kick the host', not A.recv(1, timeout=0.4))
    A.send('<ko u="%s"/>' % [u for u in hub.users.values() if u['name'] == 'Carol'][0]['id'] + R); r = B.recv(3); check('host kicks Carol', any('<ko id=' in x for x in r), r)
    B.send('<jn t="0" id="crib_999"><pr f="1" dl=""/></jn>' + R); r = B.recv(); check('unknown crib refused', r and 'r="1"' in r[0], r)
    B.send('<jn t="0" id="crib_%s"><pr f="40002" dl="0| | "/></jn>' % aid + R); B.recv(8, timeout=0.6); A.recv(8, timeout=0.6)
    A.send('<lv/>' + R); r = B.recv(2); check('host leaving closes the crib', any('<cd id=' in x for x in r), r)
    check('crib is gone', 'crib_' + aid not in hub.games['2'].rooms)
    B.s.close(); time.sleep(1.0)
    print('abuse')
    sx, _ = mpnet.connect('127.0.0.1', P, 'sesame'); sx.sendall(b'x' * (mpnet.MAX_BUFFER + 4096) if False else b'<a' * 600000)
    time.sleep(0.5); check('oversized stream dropped', Client(sx).closed(1.5))
    print('guest re-login (the game logs in again with the guest name)'); net.command('max 30')
    G1 = Client(mpnet.connect('127.0.0.1', P, 'sesame')[0]); G1.send('<a_lgu/>'); r1 = G1.recv(); gname = re.search(r' n="(Guest\d+)"', r1[0]).group(1) if r1 else ''
    G1.s.close(); time.sleep(0.5)
    G2 = Client(mpnet.connect('127.0.0.1', P, 'sesame')[0]); G2.send('<a_lru n="%s" p=""/>' % gname); r2 = G2.recv()
    check('a guest name with an empty password logs in again as the same guest', r2 and 'r="0"' in r2[0] and 'n="%s"' % gname in r2[0], (gname, r2))
    G3 = Client(mpnet.connect('127.0.0.1', P, 'sesame')[0]); G3.send('<a_lru n="%s" p=""/>' % gname); r3 = G3.recv()
    check('...but not while that guest is online: a new guest name is given', r3 and 'r="0"' in r3[0] and 'n="%s"' % gname not in r3[0], r3)
    G4 = Client(mpnet.connect('127.0.0.1', P, 'sesame')[0]); G4.send('<a_lru n="Guest77" p="secret"/>'); r4 = G4.recv()
    check('a guest name with a password is not accepted', r4 and 'r="0"' not in r4[0], r4)
    print('local single-player server: logins never fail (auto_register)')
    hub.auto_register = True
    A1 = Client(mpnet.connect('127.0.0.1', P, 'sesame')[0]); A1.send('<a_lru n="Newcomer" p="pw1"/>'); ra = A1.recv()
    check('an unknown name creates the account', ra and 'r="0"' in ra[0] and 'n="Newcomer"' in ra[0], ra)
    check('...and it is stored', hub.find_by_name('Newcomer') is not None)
    A1.s.close(); time.sleep(0.5)
    A2 = Client(mpnet.connect('127.0.0.1', P, 'sesame')[0]); A2.send('<a_lru n="Newcomer" p="pw1"/>'); rb = A2.recv()
    check('the same name and password logs in', rb and 'r="0"' in rb[0] and 'n="Newcomer"' in rb[0], rb)
    A2.s.close(); time.sleep(0.5)
    A3 = Client(mpnet.connect('127.0.0.1', P, 'sesame')[0]); A3.send('<a_lru n="Newcomer" p="wrong"/>'); rc = A3.recv()
    check('a wrong password gives a guest session, not an error', rc and 'r="0"' in rc[0] and 'n="Guest' in rc[0], rc)
    A4 = Client(mpnet.connect('127.0.0.1', P, 'sesame')[0]); A4.send('<a_lru n="XP" p="*"/>'); rd = A4.recv()
    check('a short profile name works too', rd and 'r="0"' in rd[0] and 'n="XP"' in rd[0], rd)
    A6 = Client(mpnet.connect('127.0.0.1', P, 'sesame')[0]); A6.send('<a_lru n="../x" p="*"/>'); rf = A6.recv()
    check('a name that cannot be a folder gives a guest session', rf and 'r="0"' in rf[0] and 'n="Guest' in rf[0], rf)
    hub.auto_register = False
    A5 = Client(mpnet.connect('127.0.0.1', P, 'sesame')[0]); A5.send('<a_lru n="Nobody123" p="x"/>'); re5 = A5.recv()
    check('default (shared servers): an unknown name is still refused', re5 and 'r="0"' not in re5[0], re5)
    print('config + discovery')
    net.command('password off'); net.command('motd Hello'); c2 = mpnet.ServerConfig(os.path.join(d, 'mp', 'server.json'))
    check('config saved', c2['password'] == '' and c2['motd'] == 'Hello')
    found = mpnet.discover(0.8)
    check('LAN discovery', any(f['port'] == P and f['name'] == 'Test' for f in found), found)
    check('address parsing', mpnet.parse_address('1.2.3.4') == ('1.2.3.4', 7777) and mpnet.parse_address('fk://host:9000/') == ('host', 9000) and mpnet.parse_address('[::1]:8000') == ('::1', 8000))
    try: mpnet.parse_address('host:99999'); check('bad port rejected', False)
    except ValueError: check('bad port rejected', True)
finally:
    net.stop(); shutil.rmtree(d, ignore_errors=True)
print('\n%d passed, %d failed' % (ok, fail)); sys.exit(1 if fail else 0)
