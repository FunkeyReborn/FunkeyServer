"""FunkeyReborn multiplayer networking: host a server, join one, find servers on the local network.

Model:  one player HOSTS (own PC, a port, an optional password, a player limit) and friends JOIN
with the host's address.  The game itself always talks to its own launcher through a websocket (Ruffle in the
browser cannot open raw sockets); the launchers talk to each other with the plain TCP protocol below, which
carries the game's own Arkone stream (XML messages ended by a NUL byte) untouched.

TCP handshake (one line each way, then the raw stream):
    client -> FKR1 {"v":1,"pw":"<password>","query":false}\\n
    server -> OK {"name":..,"motd":..,"players":N,"max":N,"password":bool,...}\\n      (then the Arkone stream)
              ERR <reason>\\n    reason = password | full | banned | version | bad
    with "query":true the server answers  INFO {...}\\n  and closes (server list / ping).
    with "levels":true (offered when the server's info has "levels") the connection carries one request about the games made by the
    players instead of the game: after OK, one packet each way = 4 bytes (length, big endian) + JSON
    {"key":<secret of the launcher>,"xml":<request>,"pic":<base64 jpeg>} -> {"xml":<answer>}   or   {"picture":<id>} -> {"pic":...}
LAN discovery: UDP broadcast FKR-DISCOVER1 on port 7778, hosts answer with the same info + their TCP port.

Pure standard library.  Nothing here knows the game protocol: that is mpserver.Hub / Session.
"""
import base64, copy, os, json, socket, struct, threading, time, hmac, re

PROTO = 1
DEFAULT_PORT = 7777
DISCOVERY_PORT = 7778
VERSION = '0.1'
MAX_LINE = 2048
MAX_PACKET = 2 << 20                  # a game made by a player, with its picture
MAX_BUFFER = 1 << 20                  # a client that sends a megabyte without a NUL is not the game

DEFAULTS = {
    'name': 'FunkeyReborn server',
    'port': DEFAULT_PORT,
    'password': '',
    'max_players': 8,
    'motd': 'Welcome!',
    'allow_guests': True,
    'whitelist': False,               # True: only names in "allowed" may log in
    'allowed': [],
    'fair_play': False,               # anti-cheat (fairplay.py): a save that gains too much is refused
    'fair_coins': 5000,
    'fair_coconuts': 200,
    'fair_items': 20,
    'fair_loot_rate': 10,             # coins earned for 1 in Angus' Lab
    'banned_ips': [],
    'banned_names': [],
    'lan_discovery': True,
    'games': {},                      # values changed in the admin panel of FunkeyServer: {plugin id: {'TURN': 30}}
    'admin_password': '',             # admin panel of FunkeyServer (hash)
}


class ServerConfig:
    """<datadir>/server.json, created with the defaults on first use; command-line values can override it"""
    def __init__(s, path):
        s.path = path; s.d = copy.deepcopy(DEFAULTS)
        try:
            with open(path, encoding='utf-8') as f: s.d.update({k: v for k, v in json.load(f).items() if k in DEFAULTS})
        except FileNotFoundError: s.save()
        except Exception: pass
        s.lock = threading.RLock()
    def __getitem__(s, k): return s.d[k]
    def __setitem__(s, k, v): s.d[k] = v
    def get(s, k, default=None): return s.d.get(k, default)
    def save(s):
        try:
            os.makedirs(os.path.dirname(s.path), exist_ok=True)
            tmp = s.path + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f: json.dump(s.d, f, indent=1)
            os.replace(tmp, s.path)
        except OSError: pass


def local_ips():
    """addresses other machines can use to reach this one (LAN first)"""
    out = []
    try:
        t = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); t.connect(('10.255.255.255', 1)); out.append(t.getsockname()[0]); t.close()
    except Exception: pass
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            if ip not in out and not ip.startswith('127.'): out.append(ip)
    except Exception: pass
    return [i for i in out if not i.startswith('127.')] or ['127.0.0.1']


def parse_address(text, default_port=DEFAULT_PORT):
    """'host', 'host:port', '[::1]:7777' -> (host, port); raises ValueError"""
    t = (text or '').strip()
    t = re.sub(r'^[a-z]+://', '', t).strip('/')
    if not t: raise ValueError('empty address')
    m = re.match(r'^\[([^\]]+)\](?::(\d+))?$', t) or re.match(r'^([^:]+)(?::(\d+))?$', t)
    if not m: raise ValueError('bad address')
    port = int(m.group(2)) if m.group(2) else default_port
    if not (1 <= port <= 65535): raise ValueError('bad port')
    return m.group(1), port


class JoinError(Exception):
    """reason: password | full | banned | version | bad | unreachable | timeout"""
    def __init__(s, reason, detail=''):
        super().__init__(reason + (': ' + detail if detail else '')); s.reason = reason


def _readline(sock, limit=MAX_LINE):
    buf = b''
    while b'\n' not in buf:
        c = sock.recv(1)
        if not c: raise EOFError
        buf += c
        if len(buf) > limit: raise ValueError('line too long')
    return buf.split(b'\n', 1)[0].decode('utf-8', 'replace').strip()


def _send_packet(sock, obj):
    b = json.dumps(obj).encode('utf-8'); sock.sendall(struct.pack('>I', len(b)) + b)

def _read_packet(sock):
    def rd(n):
        b = bytearray()
        while len(b) < n:
            c = sock.recv(min(65536, n - len(b)))
            if not c: raise EOFError
            b += c
        return bytes(b)
    n = struct.unpack('>I', rd(4))[0]
    if n > MAX_PACKET: raise ValueError('packet too large')
    d = json.loads(rd(n))
    if not isinstance(d, dict): raise ValueError('bad packet')
    return d


def level_request(host, port, password, ident, packet, timeout=8.0):
    """one request about the games made by the players; raises JoinError"""
    s, info = connect(host, port, password, timeout=timeout, ident=ident, levels=True)
    try: s.settimeout(timeout); _send_packet(s, packet); return _read_packet(s)
    except (OSError, EOFError, ValueError) as e: raise JoinError('bad', str(e))
    finally: s.close()


def connect(host, port, password='', query=False, timeout=6.0, ident='', levels=False):
    """-> (socket, info) ready for the Arkone stream (query=True: socket is closed, only info is returned)"""
    try: s = socket.create_connection((host, port), timeout=timeout)
    except socket.timeout: raise JoinError('timeout', '%s:%s' % (host, port))
    except OSError as e: raise JoinError('unreachable', str(e))
    try:
        s.settimeout(timeout)
        s.sendall(('FKR1 ' + json.dumps({'v': PROTO, 'pw': password or '', 'query': bool(query), 'id': ident, **({'levels': True} if levels else {})}) + '\n').encode('utf-8'))
        line = _readline(s)
        verb, _, rest = line.partition(' ')
        if verb in ('OK', 'INFO'):
            info = json.loads(rest or '{}')
            if query: s.close(); return None, info
            s.settimeout(None); s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            return s, info
        s.close(); raise JoinError(rest.strip() or 'bad')
    except JoinError: raise
    except socket.timeout: s.close(); raise JoinError('timeout')
    except Exception as e: s.close(); raise JoinError('bad', str(e))


def discover(timeout=1.2, port=DISCOVERY_PORT):
    """servers answering on the local network -> [{'host','port','name','players','max','password','motd'}]"""
    found = {}
    sk = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sk.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1); sk.bind(('', 0)); sk.settimeout(0.2)
        for dst in ('255.255.255.255', '127.0.0.1'):
            try: sk.sendto(b'FKR-DISCOVER1', (dst, port))
            except OSError: pass
        end = time.time() + timeout
        while time.time() < end:
            try: data, addr = sk.recvfrom(4096)
            except socket.timeout: continue
            except OSError: break
            if not data.startswith(b'FKR-INFO1 '): continue
            try: info = json.loads(data[10:].decode('utf-8', 'replace'))
            except Exception: continue
            info['host'] = addr[0]; found[(addr[0], info.get('port'))] = info
    finally: sk.close()
    return sorted(found.values(), key=lambda i: (i.get('name', ''), i['host']))


class NetServer:
    """the listening side: TCP port for players, UDP port for LAN discovery"""
    def __init__(s, hub, cfg, log=print, bind='0.0.0.0'):
        s.hub = hub; s.cfg = cfg; s.log = log; s.bind = bind
        s.tcp = None; s.udp = None; s.running = False
        s.conns = {}                  # session -> socket
        s.lock = threading.RLock()
        s.started = time.time()
        hub.policy = s               # login rules (bans, whitelist, guests)

    # ---------------------------------------------------------------- info
    def info(s):
        return {'name': s.cfg['name'], 'motd': s.cfg['motd'], 'players': len(s.players()), 'max': s.cfg['max_players'],
                'password': bool(s.cfg['password']), 'proto': PROTO, 'version': VERSION, 'port': s.port,
                'levels': 1, 'guests': bool(s.cfg['allow_guests']), 'whitelist': bool(s.cfg['whitelist'])}

    def players(s):
        out = []; live = s.live()
        for x in list(s.hub.sessions):
            if x.user and (x not in s.conns or x in live):
                out.append({'name': x.user['name'], 'id': x.user['id'], 'guest': bool(x.guest), 'ip': getattr(x, 'ip', ''),
                            'since': int(getattr(x, 'since', 0)), 'remote': x in s.conns})
        return out

    # The game opens a new connection each time it logs in (guest test, refused name, then the real login) and does not always
    # close the previous one.  A launcher therefore gives an id: its connections are one player, and only the last login counts.
    def live(s):
        """the connection of each player: the last one that logged in, for each launcher"""
        with s.lock: items = list(s.conns)
        best = {}
        for x in items:
            k = getattr(x, 'ident', '') or x
            if k not in best or (bool(x.user), x.since) >= (bool(best[k].user), best[k].since): best[k] = x
        return set(best.values())

    def remote_count(s, but=''):
        return len([x for x in s.live() if not but or getattr(x, 'ident', '') != but])

    def close_old(s, ident):
        """a launcher that keeps opening connections: forget its silent ones (the game says something every 30 s)"""
        with s.lock: items = [(x, c) for x, c in s.conns.items() if x.ident == ident and time.time() - x.last > 75]
        for x, c in items:
            try: c.shutdown(socket.SHUT_RDWR)
            except OSError: pass

    # ---------------------------------------------------------------- life cycle
    def start(s):
        t = socket.socket(socket.AF_INET, socket.SOCK_STREAM); t.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        t.bind((s.bind, int(s.cfg['port']))); t.listen(16); s.tcp = t; s.port = t.getsockname()[1]; s.running = True
        threading.Thread(target=s._accept, daemon=True, name='fk-accept').start()
        if s.cfg['lan_discovery']:
            try:
                u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); u.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                u.bind((s.bind, DISCOVERY_PORT)); s.udp = u
                threading.Thread(target=s._discovery, daemon=True, name='fk-discovery').start()
            except OSError as e: s.log('mp: LAN discovery off (port %d busy: %s)' % (DISCOVERY_PORT, e))
        s.log('mp: server "%s" listening on %s:%d' % (s.cfg['name'], s.bind, s.port))
        return s

    def stop(s):
        s.running = False
        for sk in (s.tcp, s.udp):
            try: sk and sk.shutdown(socket.SHUT_RDWR)       # Linux: wakes accept(), which would still take one more player
            except OSError: pass
            try: sk and sk.close()
            except OSError: pass
        with s.lock: items = list(s.conns.items())
        for sess, c in items:
            try: c.shutdown(socket.SHUT_RDWR)
            except OSError: pass
            try: c.close()
            except OSError: pass
        if getattr(s.hub, 'policy', None) is s: s.hub.policy = None

    # ---------------------------------------------------------------- rules (called by the hub)
    def login_ok(s, name, sess):
        n = (name or '').strip().lower()
        if n in [x.lower() for x in s.cfg['banned_names']]: s.log('mp: refused (banned name)', name); return False
        if s.cfg['whitelist'] and n not in [x.lower() for x in s.cfg['allowed']]: s.log('mp: refused (not whitelisted)', name); return False
        return True

    def guest_ok(s, sess):
        if not s.cfg['allow_guests'] or s.cfg['whitelist']: return False
        return True

    # ---------------------------------------------------------------- sockets
    def _accept(s):
        while s.running:
            try: c, addr = s.tcp.accept()
            except OSError: break
            threading.Thread(target=s._client, args=(c, addr), daemon=True, name='fk-client').start()

    def _discovery(s):
        while s.running:
            try: data, addr = s.udp.recvfrom(256)
            except OSError: break
            if data.strip() == b'FKR-DISCOVER1':
                try: s.udp.sendto(b'FKR-INFO1 ' + json.dumps(s.info()).encode('utf-8'), addr)
                except OSError: pass

    def _client(s, c, addr):
        ip = addr[0]; sess = None
        try:
            c.settimeout(8)
            line = _readline(c)
            verb, _, rest = line.partition(' ')
            req = json.loads(rest) if verb == 'FKR1' else None
            if not isinstance(req, dict): c.sendall(b'ERR bad\n'); return
            if int(req.get('v', 0)) != PROTO: c.sendall(b'ERR version\n'); return
            if req.get('query'): c.sendall(b'INFO ' + json.dumps(s.info()).encode('utf-8') + b'\n'); return
            if ip in s.cfg['banned_ips']: s.log('mp: refused (banned ip)', ip); c.sendall(b'ERR banned\n'); return
            pw = s.cfg['password']
            if pw and not hmac.compare_digest(str(req.get('pw', '')).encode('utf-8'), pw.encode('utf-8')):
                s.log('mp: refused (wrong password)', ip); c.sendall(b'ERR password\n'); return
            if req.get('levels'): return s._levels(c, str(req.get('id') or '')[:40])
            ident = str(req.get('id') or '')[:40]; limit = max(1, int(s.cfg['max_players']))
            if ident: s.close_old(ident)
            if s.remote_count(ident) >= limit or len(s.conns) >= limit * 6 + 4:
                c.sendall(b'ERR full\n'); return
            c.sendall(b'OK ' + json.dumps(s.info()).encode('utf-8') + b'\n')
            c.settimeout(None); c.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1); c.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            wl = threading.Lock()
            def out(b):
                try:
                    with wl: c.sendall(b)
                except OSError: pass
            sess = s.hub.new_session(out, '%s:%s' % addr[:2])
            sess.ip = ip; sess.since = time.time(); sess.ident = ident
            sess.closer = lambda: c.shutdown(socket.SHUT_RDWR)
            with s.lock: s.conns[sess] = c
            s.log('mp: connection from', ip)
            while s.running:
                d = c.recv(8192)
                if not d: break
                sess.feed(d)
                if len(sess.buf) > MAX_BUFFER: s.log('mp: dropped %s (oversized message)' % ip); break
        except (EOFError, ValueError, OSError, SyntaxError): pass          # SyntaxError: unreadable XML
        finally:
            if sess is not None:
                with s.lock: s.conns.pop(sess, None)
                s.hub.drop(sess)
            try: c.close()
            except OSError: pass

    def _levels(s, c, ident):
        """one request about the games made by the players; the player is the one who is logged in through the same launcher"""
        c.sendall(b'OK {}\n'); c.settimeout(8); q = _read_packet(c)
        if 'picture' in q: p = s.hub.levels.picture(q['picture']); return _send_packet(c, {'pic': base64.b64encode(p).decode() if p else ''})
        me = max((x for x in s.live() if ident and getattr(x, 'ident', '') == ident and x.user), key=lambda x: x.since, default=None)
        try: pic = base64.b64decode(str(q.get('pic') or ''))
        except ValueError: pic = None
        _send_packet(c, {'xml': s.hub.level_request(me, str(q.get('key') or ''), str(q.get('xml', '')), pic)})

    # ---------------------------------------------------------------- admin
    def find_session(s, name):
        n = name.strip().lower()
        for x in list(s.hub.sessions):
            if x.user and x.user['name'].lower() == n: return x
        return None

    def _force_close(s, x):
        """close the connection and forget the session at once (on Windows shutdown() does not wake the reader thread)"""
        try: x.closer()
        except OSError: pass
        with s.lock: s.conns.pop(x, None)
        s.hub.drop(x)

    def kick(s, name):
        x = s.find_session(name)
        if not x: return False
        if getattr(x, 'closer', None):
            s._force_close(x); return True
        return False                  # the host's own local session cannot be kicked

    def ban(s, who):
        """name or ip"""
        who = who.strip()
        if re.match(r'^\d+\.\d+\.\d+\.\d+$', who):
            if who not in s.cfg['banned_ips']: s.cfg['banned_ips'].append(who)
            for x in list(s.hub.sessions):
                if getattr(x, 'ip', '') == who and getattr(x, 'closer', None): s._force_close(x)
        else:
            if who.lower() not in [b.lower() for b in s.cfg['banned_names']]: s.cfg['banned_names'].append(who)
            s.kick(who)
        s.cfg.save()

    def unban(s, who):
        n0 = len(s.cfg['banned_ips']) + len(s.cfg['banned_names'])
        s.cfg['banned_ips'] = [x for x in s.cfg['banned_ips'] if x != who]
        s.cfg['banned_names'] = [x for x in s.cfg['banned_names'] if x.lower() != who.lower()]
        s.cfg.save(); return len(s.cfg['banned_ips']) + len(s.cfg['banned_names']) != n0

    def command(s, line):
        """admin console; returns the text to print"""
        a = line.strip().split(None, 1); cmd = a[0].lower() if a else ''; arg = a[1].strip() if len(a) > 1 else ''
        c = s.cfg
        if cmd in ('help', '?'):
            return ('list | kick <name> | ban <name|ip> | unban <name|ip> | banlist | motd <text> | name <text> | password <pw|off> | max <n>\n'
                    'whitelist on|off|add <name>|remove <name>|list | guests on|off | fairplay on|off | info | stop\n'
                    'levels (games made by the players) | dellevel <number>')
        if cmd == 'list':
            p = s.players()
            return '\n'.join('%-16s %s%s' % (x['name'], x['ip'] or 'local', '  (guest)' if x['guest'] else '') for x in p) or 'nobody online'
        if cmd == 'kick': return ('kicked ' + arg) if arg and s.kick(arg) else 'no such remote player'
        if cmd == 'ban': s.ban(arg); return 'banned ' + arg if arg else 'ban <name|ip>'
        if cmd == 'unban': return ('unbanned ' + arg) if s.unban(arg) else 'not in the ban list'
        if cmd == 'banlist': return 'ips: %s\nnames: %s' % (', '.join(c['banned_ips']) or '-', ', '.join(c['banned_names']) or '-')
        if cmd == 'motd': c['motd'] = arg; c.save(); return 'motd set'
        if cmd == 'name': c['name'] = arg or c['name']; c.save(); return 'name: ' + c['name']
        if cmd == 'password': c['password'] = '' if arg.lower() in ('', 'off', 'none') else arg; c.save(); return 'password ' + ('set' if c['password'] else 'off')
        if cmd == 'max':
            if arg.isdigit() and 1 <= int(arg) <= 64: c['max_players'] = int(arg); c.save(); return 'max players: ' + arg
            return 'max <1-64>'
        if cmd == 'guests': c['allow_guests'] = arg.lower() == 'on'; c.save(); return 'guests ' + ('on' if c['allow_guests'] else 'off')
        if cmd == 'fairplay': c['fair_play'] = arg.lower() == 'on'; c.save(); return 'fair play ' + ('on' if c['fair_play'] else 'off')
        if cmd == 'whitelist':
            w = arg.split(None, 1); sub = w[0].lower() if w else ''
            if sub in ('on', 'off'): c['whitelist'] = sub == 'on'; c.save(); return 'whitelist ' + sub
            if sub == 'add' and len(w) > 1: c['allowed'].append(w[1]); c.save(); return 'added ' + w[1]
            if sub == 'remove' and len(w) > 1: c['allowed'] = [x for x in c['allowed'] if x.lower() != w[1].lower()]; c.save(); return 'removed ' + w[1]
            if sub == 'list': return ', '.join(c['allowed']) or '-'
            return 'whitelist on|off|add <name>|remove <name>|list'
        if cmd == 'levels':
            return '\n'.join('%-5s %-8s %-20s by %-16s %d plays, %d/5 (%d votes)' % (l['id'], l['game'], l['name'], l['author'], l['plays'], l['rating'], l['votes']) for l in s.hub.levels.listing()) or 'no shared game'
        if cmd == 'dellevel': return ('removed ' + arg) if s.hub.levels.remove(arg) else 'dellevel <number> (see: levels)'
        if cmd == 'info': i = s.info(); return '\n'.join('%s: %s' % kv for kv in i.items())
        if cmd == 'stop': return 'STOP'
        return 'unknown command (help)'
