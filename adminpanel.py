"""Web admin panel of FunkeyServer: http://127.0.0.1:7780

Only this PC can open it unless --admin-bind says otherwise, and it always asks for the admin password (made at the first start).
The launcher of FunkeyReborn opens the same panel for the local server of the game (local=True): only this PC, no password, a key used once instead.
Nothing here is encrypted: over the internet, use a VPN or an SSH tunnel rather than an open port.
"""
import collections, hmac, http.server, ipaddress, json, os, re, secrets, shutil, socket, threading, time

import gifts, mpserver

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_PORT = 7780
SESSION_HOURS = 12
MAX_BODY = 1 << 16

# What can be tuned in the games: plugin id -> [(attribute, min, max)].  The limits are what the screens of the games can show.
TUNABLE = {
    '9': [('TURN', 5, 99), ('MISSES', 1, 3)],
    '3': [('HP', 20, 1000), ('LIVES', 1, 3)],
    '5': [('SHOTS', 1, 5), ('IDLE', 20, 300)],
    '6': [('TURN', 10, 99), ('MISSES', 1, 5)],
    '4': [('TURN', 5, 99), ('LIVES', 1, 3)],
    '8': [('ROUND', 20, 99), ('WINS', 1, 2)],
    '11': [('TURN', 10, 99)],
    '12': [('TURN', 10, 99), ('MISSES', 1, 3)],
}


class Problem(Exception):
    """shown to the admin as it is"""


class RingLog:
    """keeps the last lines of the log for the panel"""
    def __init__(self, out, size=400): self.out = out; self.lines = collections.deque(maxlen=size); self.n = 0
    def __call__(self, *a):
        self.n += 1; self.lines.append((self.n, time.strftime('%H:%M:%S ') + ' '.join(map(str, a))[:400])); self.out(*a)


def apply_tuning(hub, cfg):
    """values saved in server.json -> the games (at start)"""
    for pid, vals in (cfg['games'] or {}).items():
        for key, lo, hi in TUNABLE.get(pid, ()):
            v = vals.get(key) if isinstance(vals, dict) else None
            if pid in hub.games and isinstance(v, int) and lo <= v <= hi: setattr(hub.games[pid], key, v)


def text(b, key, limit, need=False):
    v = b.get(key, '')
    if not isinstance(v, str): raise Problem('bad value: ' + key)
    v = re.sub(r'[\x00-\x1f\x7f]', ' ', v).strip()
    if len(v) > limit: raise Problem('%s: %d characters at most' % (key, limit))
    if need and not v: raise Problem('%s is empty' % key)
    return v


class LocalNet:
    """the server inside the game: nobody else can come in, so there is no port, no ban and nobody to disconnect"""
    port = 0
    def __init__(self, hub, cfg): self.hub = hub; self.cfg = cfg
    def players(self):
        live = {x.user['id']: x for x in list(self.hub.sessions) if x.user}          # the game keeps a few connections of the same player
        return [{'id': i, 'name': x.user['name'], 'guest': bool(x.guest), 'ip': '', 'since': 0} for i, x in live.items()]


LOCAL_ACTIONS = {'gift', 'game', 'dellevel', 'account_password', 'account_delete'}


class Panel:
    def __init__(self, hub, net, log, bind='127.0.0.1', port=DEFAULT_PORT, on_stop=None, local=False):
        self.local = local; self.keys = {}; self.cookie = 'fklocal' if local else 'fkadmin'          # cookies are shared by every port of a PC
        self.hub = hub; self.net = net; self.cfg = net.cfg; self.log = log; self.bind = bind; self.want = port; self.on_stop = on_stop
        self.sessions = {}; self.fails = {}; self.lock = threading.RLock(); self.started = time.time(); self.srv = None

    # ------------------------------------------------------------ password
    def set_password(self, pw):
        if len(pw) < 8: raise Problem('8 characters at least')
        self.cfg['admin_password'] = mpserver.hash_pw(pw); self.cfg.save()
        with self.lock: self.sessions.clear()

    def first_password(self):
        """-> the password made for the first start, None if there is already one"""
        if self.cfg['admin_password']: return None
        pw = '-'.join(secrets.token_hex(2) for _ in range(3)); self.set_password(pw); return pw

    def login(self, ip, pw):
        with self.lock:
            now = time.time(); f = [t for t in self.fails.get(ip, []) if now - t < 60]; self.fails[ip] = f
            if len(f) >= 5: raise Problem('too many attempts, wait a minute')
            if not isinstance(pw, str) or not self.cfg['admin_password'] or not mpserver.check_pw(self.cfg['admin_password'], pw[:200]):
                f.append(now); self.log('admin: wrong password from', ip); raise Problem('wrong password')
            self.fails.pop(ip, None); self.sessions = {k: t for k, t in self.sessions.items() if t > now}
            tok = secrets.token_urlsafe(32); self.sessions[tok] = now + SESSION_HOURS * 3600
        self.log('admin: login from', ip); return tok

    def key(self):
        """opens the panel once, within a minute: /?k=<key> (given by the launcher to the window of the game)"""
        with self.lock:
            now = time.time(); self.keys = {k: t for k, t in self.keys.items() if t > now}; k = secrets.token_urlsafe(32); self.keys[k] = now + 60; return k

    def use_key(self, k):
        with self.lock:
            now = time.time()
            if self.keys.pop(k, 0) <= now: return None
            self.sessions = {s: t for s, t in self.sessions.items() if t > now}
            tok = secrets.token_urlsafe(32); self.sessions[tok] = now + SESSION_HOURS * 3600; return tok

    def logged(self, tok):
        with self.lock: return bool(tok) and self.sessions.get(tok, 0) > time.time()

    # ------------------------------------------------------------ what the page shows
    def state(self, since=0):
        hub, c = self.hub, self.cfg; live = {p['id']: p for p in self.net.players()}
        rooms = []
        for pid, g in list(hub.games.items()):
            if pid in TUNABLE:
                with g.lock: rs = list(g.rooms.values())
                rooms += [{'game': g.NAME, 'players': [p.name() for p in list(r.players)], 'state': r.state} for r in rs]
        chat = hub.games.get('2')
        for rid, r in list(getattr(chat, 'rooms', {}).items()):
            rooms.append({'game': 'Crib' if r['type'] == 'crib' else 'Chat room ' + str(r['type']), 'players': [m['n'] for m in list(r['users'].values())], 'state': 'chat'})
        where = {n: r['game'] for r in rooms for n in r['players']}
        accounts = []
        for u in list(hub.users.values()):
            if u['id'] != mpserver.BOT_ID: accounts.append({'id': u['id'], 'name': u['name'], 'friends': len([f for f in u.get('friends', []) if f in hub.users]), 'online': u['id'] in live, 'gifts': hub.gifts.waiting(u['id'])})
        return {
            'local': self.local, 'uptime': int(time.time() - self.started), 'port': self.net.port, 'addresses': self.addresses(),
            'players': [{'id': p['id'], 'name': p['name'], 'guest': p['guest'], 'ip': p['ip'], 'since': p['since'], 'at': where.get(p['name'], '')} for p in live.values()],
            'rooms': rooms, 'accounts': sorted(accounts, key=lambda a: a['name'].lower()),
            'settings': {'name': c['name'], 'motd': c['motd'], 'max_players': c['max_players'], 'allow_guests': bool(c['allow_guests']), 'whitelist': bool(c['whitelist']), 'has_password': bool(c['password']), 'fair_play': bool(c['fair_play'])},
            'allowed': c['allowed'], 'banned_names': c['banned_names'], 'banned_ips': c['banned_ips'],
            'games': [{'id': pid, 'name': hub.games[pid].NAME, 'values': [{'key': k, 'value': getattr(hub.games[pid], k), 'default': getattr(type(hub.games[pid]), k), 'min': lo, 'max': hi} for k, lo, hi in ks]}
                      for pid, ks in TUNABLE.items() if pid in hub.games],
            'levels': sorted(hub.levels.listing(), key=lambda l: -l['updated']),
            'log': [l for l in list(self.log.lines) if l[0] > since],
        }

    def addresses(self):
        import mpnet
        if self.local: return []
        return ['%s:%d' % (ip, self.net.port) for ip in mpnet.local_ips()]

    # ------------------------------------------------------------ actions: POST /api/<name>
    def session_of(self, uid):
        x = next((s for s in list(self.hub.sessions) if s.user and s.user['id'] == uid), None)
        if not x: raise Problem('this player has left')
        return x

    def do_kick(self, b):
        x = self.session_of(b.get('id')); n = x.name()
        if not getattr(x, 'closer', None): raise Problem('this player cannot be disconnected')
        self.net._force_close(x); return 'kicked ' + n

    def do_gift(self, b):
        """to: id of a player or of an account; the rest: see gifts.clean"""
        uid = b.get('to')
        if not isinstance(uid, str): raise Problem('unknown player')
        try: g = gifts.clean(b); r = self.hub.gifts.give(uid, g)
        except ValueError as e: raise Problem(str(e))
        n = next((x.name() for x in list(self.hub.sessions) if x.user and x.user['id'] == uid), None) or self.hub.users[uid]['name']
        self.log('admin: gift for', n, json.dumps({k: v for k, v in g.items() if k != 'text'})[:300]); return r

    def catalog(self):
        """names of the items, when the server runs next to a game (the launcher sets hub.catalog)"""
        c = getattr(self.hub, 'catalog', None)
        try: return c() if c else {'items': [], 'familiars': []}
        except Exception as e: self.log('admin: no catalog', repr(e)); return {'items': [], 'familiars': []}

    def do_dellevel(self, b):
        if not self.hub.levels.remove(text(b, 'id', 12, True)): raise Problem('this game is not here any more')
        return 'game removed'

    def do_ban(self, b):
        who = text(b, 'who', 64, True)
        try: who = str(ipaddress.ip_address(who))
        except ValueError: pass
        self.net.ban(who); return 'banned ' + who
    def do_unban(self, b):
        who = text(b, 'who', 64, True); self.net.unban(who); return 'unbanned ' + who

    def do_allow(self, b):
        who = text(b, 'who', 24, True)
        if who.lower() not in [x.lower() for x in self.cfg['allowed']]: self.cfg['allowed'] = self.cfg['allowed'] + [who]; self.cfg.save()
        return 'added ' + who
    def do_disallow(self, b):
        who = text(b, 'who', 24, True); self.cfg['allowed'] = [x for x in self.cfg['allowed'] if x.lower() != who.lower()]; self.cfg.save(); return 'removed ' + who

    def do_settings(self, b):
        new = {'name': text(b, 'name', 40, True), 'motd': text(b, 'motd', 200)}
        n = b.get('max_players')
        if type(n) is not int or not 1 <= n <= 64: raise Problem('max players: 1 to 64')
        new['max_players'] = n
        for k in ('allow_guests', 'whitelist'):
            if type(b.get(k)) is not bool: raise Problem('bad value: ' + k)
            new[k] = b[k]
        if type(b.get('fair_play')) is bool: new['fair_play'] = b['fair_play']
        if b.get('clear_password') is True: new['password'] = ''
        elif b.get('password'): new['password'] = text(b, 'password', 60)
        for k, v in new.items(): self.cfg[k] = v
        self.cfg.save(); return 'saved'

    def do_game(self, b):
        """values: {key: number}, or null to go back to the default"""
        pid = b.get('id'); g = self.hub.games.get(pid) if isinstance(pid, str) else None; vals = b.get('values')
        if not g or pid not in TUNABLE or not isinstance(vals, dict): raise Problem('unknown game')
        ok = {}
        for k, lo, hi in TUNABLE[pid]:
            v = vals.get(k)
            if v is None: continue
            if type(v) is not int or not lo <= v <= hi: raise Problem('%s: %d to %d' % (k, lo, hi))
            ok[k] = v
        for k, _lo, _hi in TUNABLE[pid]: setattr(g, k, ok.get(k, getattr(type(g), k)))
        games = dict(self.cfg['games'] or {}); keep = {k: v for k, v in ok.items() if v != getattr(type(g), k)}
        if keep: games[pid] = keep
        else: games.pop(pid, None)
        self.cfg['games'] = games; self.cfg.save(); return 'saved'

    def account(self, b):
        u = self.hub.users.get(b.get('id')) if isinstance(b.get('id'), str) else None
        if not u or u['id'] == mpserver.BOT_ID: raise Problem('unknown account')
        return u

    def do_account_password(self, b):
        u = self.account(b); pw = b.get('password')
        if not isinstance(pw, str) or not 1 <= len(pw) <= 60: raise Problem('password: 1 to 60 characters')
        with self.hub.lock: u['pw'] = mpserver.hash_pw(pw); self.hub._save()
        return 'password changed for ' + u['name']

    def do_account_delete(self, b):
        u = self.account(b)
        if self.local and any(x.user and x.user['id'] == u['id'] for x in list(self.hub.sessions)): raise Problem(u['name'] + ' is playing right now')
        for x in list(self.hub.sessions):
            if x.user and x.user['id'] == u['id'] and getattr(x, 'closer', None): self.net._force_close(x)
        with self.hub.lock:
            self.hub.users.pop(u['id'], None); self.hub.gifts.forget(u['id'])
            for o in self.hub.users.values():
                if u['id'] in o.get('friends', []): o['friends'].remove(u['id'])
            self.hub._save()
        base = os.path.realpath(os.path.join(self.hub.dir, 'profiles')); d = os.path.realpath(os.path.join(base, u['name'].lower()))
        if os.path.dirname(d) == base and os.path.isdir(d): shutil.rmtree(d, ignore_errors=True)
        return 'deleted ' + u['name']

    def do_admin_password(self, b):
        if not mpserver.check_pw(self.cfg['admin_password'], str(b.get('old', ''))[:200]): raise Problem('wrong password')
        self.set_password(str(b.get('new', ''))[:200]); return 'changed'

    def do_stop(self, b):
        if not self.on_stop: raise Problem('not available')
        threading.Timer(0.5, self.on_stop).start(); return 'stopping'

    # ------------------------------------------------------------ http
    def start(self):
        panel = self
        class Handler(http.server.BaseHTTPRequestHandler):
            server_version = 'FunkeyServer'; sys_version = ''
            def setup(self): super().setup(); self.connection.settimeout(20)
            def log_message(self, *a): pass
            def do_GET(self): panel.serve(self, False)
            def do_POST(self): panel.serve(self, True)
        class Server(http.server.ThreadingHTTPServer):
            daemon_threads = True; allow_reuse_address = os.name != 'nt'
            address_family = socket.AF_INET6 if ':' in panel.bind else socket.AF_INET
            def handle_error(self, *a): pass
        self.srv = Server((self.bind, self.want), Handler); self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True, name='fk-admin').start(); return self

    def stop(self):
        if self.srv: self.srv.shutdown(); self.srv.server_close(); self.srv = None

    def host_ok(self, host):
        """a web site cannot reach the panel through a name of its own that points to this PC (DNS rebinding): addresses and localhost only"""
        h = re.sub(r':\d+$', '', host or '').strip('[]').lower()
        if h == 'localhost': return True
        try: ipaddress.ip_address(h); return True
        except ValueError: return h == socket.gethostname().lower()

    def serve(self, h, post):
        def send(code, body, ctype='application/json', **extra):
            b = body if isinstance(body, bytes) else json.dumps(body).encode()
            h.send_response(code); h.send_header('Content-Type', ctype); h.send_header('Content-Length', str(len(b)))
            for k, v in {'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff', 'X-Frame-Options': 'DENY', 'Referrer-Policy': 'no-referrer', **{k.replace('_', '-'): v for k, v in extra.items()}}.items(): h.send_header(k, v)
            h.end_headers(); h.wfile.write(b)
        try:
            path, _, query = h.path.partition('?'); ip = h.client_address[0]
            if not self.host_ok(h.headers.get('Host')): return send(403, {'error': 'open the panel by its address'})
            m = re.search(r'(?:^|;\s*)%s=([\w-]+)' % self.cookie, h.headers.get('Cookie', '')); tok = m.group(1) if m else ''
            if not post:
                if path == '/' and query.startswith('k='):
                    t = self.use_key(query[2:])
                    return send(302, b'', Location='/', **({'Set_Cookie': '%s=%s; HttpOnly; SameSite=Strict; Path=/; Max-Age=%d' % (self.cookie, t, SESSION_HOURS * 3600)} if t else {}))
                if path == '/':
                    nonce = secrets.token_urlsafe(16)
                    with open(os.path.join(HERE, 'adminpanel.html'), encoding='utf-8') as f: page = f.read().replace('%NONCE%', nonce).replace('%LOCAL%', '1' if self.local else '').encode()
                    return send(200, page, 'text/html; charset=utf-8', Content_Security_Policy="default-src 'none'; script-src 'nonce-%s'; style-src 'nonce-%s'; connect-src 'self'; img-src data:; form-action 'none'; base-uri 'none'; frame-ancestors 'none'" % (nonce, nonce))
                if path == '/api/state':
                    if not self.logged(tok): return send(401, {'error': 'login'})
                    m = re.fullmatch(r'since=(\d{1,12})', query); return send(200, self.state(int(m.group(1)) if m else 0))
                if path == '/api/catalog': return send(200, self.catalog()) if self.logged(tok) else send(401, {'error': 'login'})
                return send(404, {'error': 'not found'})
            # the header cannot be sent by a form or a page of another site
            if h.headers.get('X-Funkey-Admin') != '1': return send(403, {'error': 'refused'})
            try: n = int(h.headers.get('Content-Length', 0))
            except ValueError: n = -1
            if not 0 <= n <= MAX_BODY: h.close_connection = True; return send(413, {'error': 'too large'})
            try: b = json.loads(h.rfile.read(n) or b'{}')
            except ValueError: b = None
            if not isinstance(b, dict): return send(400, {'error': 'bad request'})
            try:
                if path == '/api/login':
                    return send(200, {'ok': 1}, Set_Cookie='%s=%s; HttpOnly; SameSite=Strict; Path=/; Max-Age=%d' % (self.cookie, self.login(ip, b.get('password')), SESSION_HOURS * 3600))
                if not self.logged(tok): return send(401, {'error': 'login'})
                if path == '/api/logout':
                    with self.lock: self.sessions.pop(tok, None)
                    return send(200, {'ok': 1})
                m = re.fullmatch(r'/api/([a-z_]+)', path); fn = getattr(self, 'do_' + m.group(1), None) if m and (not self.local or m.group(1) in LOCAL_ACTIONS) else None
                if not fn: return send(404, {'error': 'not found'})
                r = fn(b)
                if m.group(1) != 'settings': self.log('admin:', r)
                return send(200, {'ok': r})
            except Problem as e: return send(400, {'error': str(e)})
        except (OSError, ValueError): pass
        except Exception as e:
            self.log('admin: error', repr(e))
            try: send(500, {'error': 'internal error, see the log'})
            except OSError: pass
