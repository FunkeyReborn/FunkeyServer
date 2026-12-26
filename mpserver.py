"""FunkeyReborn local multiplayer server (Arkone protocol) - pure Python, no dependency.

The game talks to its "Arkone" servers with an XMLSocket: XML messages ended by a NUL byte.
A client message looks like  <xml .../>SID|PID|PID|BID#  (routing part after the XML), the server answers
plain XML + NUL.  The format was taken from the game's own code and from the Terra emulator.

This module knows nothing about HTTP or Ruffle: a transport (websocket in launcher.py, or a raw TCP
listener) creates a Session per connection, feeds it the bytes it receives and sends what the session
pushes through its `out` callback.

Accounts (the "unique Funkey name") live in <datadir>/users.json.
"""
import os, json, re, threading, time, itertools, random, hashlib, hmac
import xml.etree.ElementTree as ET
from xml.sax.saxutils import quoteattr
import fairplay, gifts, levels, world

BOT_ID = '1000'
BOT_NAME = 'FunkeyBot'
SERVICE_ID = '1'
PING_SECONDS = '30'
PROFILE = ('av', 'cs', 'cm', 'fn', 'ln', 't', 'b', 'g')      # what u_sup may store about a player

NAME_OK = re.compile(r"^\w[\w .'\-]{0,23}$")                        # profile names of the game: short, spaces, accents

def hash_pw(pw, salt=None):
    """salted PBKDF2: 'pbkdf2$<salt>$<hash>' (accounts are never stored in clear)"""
    salt = salt or os.urandom(8).hex()
    return 'pbkdf2$%s$%s' % (salt, hashlib.pbkdf2_hmac('sha256', pw.encode('utf-8'), salt.encode(), 60000).hex())

def check_pw(stored, pw):
    if stored.startswith('pbkdf2$'):
        _, salt, _h = stored.split('$', 2)
        return hmac.compare_digest(stored, hash_pw(pw, salt))
    return hmac.compare_digest(stored.encode('utf-8'), pw.encode('utf-8'))     # old accounts saved in clear

def q(v):
    return quoteattr(str(v))

def parse(raw):
    try: return ET.fromstring(raw)
    except ET.ParseError: return ET.fromstring(re.sub(r'"(?=[A-Za-z_]+=")', '" ', raw))      # <_ep ... dx="1"extP="2"/>

def xml(tag, **attrs):
    return '<%s%s/>' % (tag, ''.join(' %s=%s' % (k, q(v)) for k, v in attrs.items()))

class Hub:
    def __init__(s, datadir, host='a1.mattel.com', port=80, log=print, debug=False):
        s.dir = datadir; s.host = host; s.port = port; s.log = log; s.debug = debug
        s.lock = threading.RLock()
        s.sessions = set()
        s.users = {}                      # id(str) -> {id,name,pw,q,a,friends,status}
        s.next_id = 1000
        s.next_guest = 1
        s.games = {}                      # plugin id -> Game plugin instance
        s.auto_register = False           # single-player local server: any login that would fail becomes a new account or a guest session
        s.policy = None                   # optional: login_ok(name, session), guest_ok(session) (see mpnet.NetServer)
        os.makedirs(datadir, exist_ok=True)
        s.path = os.path.join(datadir, 'users.json')
        s._load()
        s.levels = levels.Levels(os.path.join(datadir, 'levels'), log)        # games made by the players
        s.bot = BotSession(s)
        s.users[BOT_ID] = s.bot.user
        s.next_id = max(s.next_id, 1000)
        for g in GAMES: s.games[g.PID] = g(s)
        s.games['10'] = Trunk(s)
        s.games['2'] = Chat(s)
        s.gifts = s.games[gifts.PID] = gifts.Gifts(s)           # what the admin gives to the players
        s.games[world.PID] = world.World(s)                        # who stands where in the worlds

    def fire_login(s, sess):
        for p in getattr(s, 'plugins', ()):
            try: p.on_login(sess)
            except Exception as e: s.log('plugin %s on_login failed: %r' % (p.id, e))

    # ------------------------------------------------------------ accounts
    def _load(s):
        try:
            d = json.load(open(s.path, encoding='utf-8'))
            s.users = d.get('users', {}); s.next_id = d.get('next_id', 1000)
        except Exception:
            pass

    def _save(s):
        s._save_users()

    def find_by_name(s, name):
        n = name.strip().lower()
        for u in s.users.values():
            if u['name'].lower() == n: return u
        return None

    def _save_users(s):
        d = dict(s.users); d.pop(BOT_ID, None)
        tmp = s.path + '.tmp'
        json.dump({'users': d, 'next_id': s.next_id}, open(tmp, 'w', encoding='utf-8'), indent=1)
        os.replace(tmp, s.path)

    def level_request(s, sess, key, raw, picture=None):
        """a request about the games made by the players. sess: the connection of the player who asks, key: secret of his launcher.
        An account owns its games; a player without an account owns them through his launcher"""
        if '<!' in raw: raise ValueError('unexpected XML')                # no DTD, no entities
        el = ET.fromstring(raw); u = sess.user if sess is not None else None; owner = ''
        if u: owner = 'u' + u['id'] if not sess.guest else 'k' + hashlib.sha256(key.encode()).hexdigest()[:32] if len(key) >= 16 else ''
        return ET.tostring(s.levels.handle(el, owner, u['name'] if u else '', picture), encoding='unicode')

    def register(s, name, pw, any_name=False, **extra):
        """-> (code, user).  0 ok, 1 name already taken, 2 bad name.  any_name: profile names of the local game (short, spaces, accents)"""
        name = (name or '').strip()
        if any_name: ok = NAME_OK.match(name) and not re.fullmatch(r'(?i)guest\d+', name)
        else: ok = re.match(r'^[A-Za-z0-9_\-]{3,16}$', name)
        if not ok: return 2, None
        with s.lock:
            if s.find_by_name(name): return 1, None
            s.next_id += 1
            u = {'id': str(s.next_id), 'name': name, 'pw': hash_pw(pw), 'friends': [], 'status': 0}
            u.update(extra)
            s.users[u['id']] = u; s._save()
            return 0, u

    def person(s, uid):
        """account, or guest who is online"""
        u = s.users.get(uid)
        if u: return u
        x = s.online(uid); return x.user if x else None

    def online(s, uid):
        if uid == BOT_ID: return s.bot
        for x in list(s.sessions):
            if x.user and x.user['id'] == uid: return x
        return None

    def new_session(s, out, peer=''):
        x = Session(s, out, peer)
        x.since = time.time()
        with s.lock: s.sessions.add(x)
        return x

    def drop(s, x):
        """remove a session; safe to call twice (a kick drops it at once, the reader thread drops it again when it wakes up)"""
        with s.lock:
            if x.dead: return
            x.dead = True
            s.sessions.discard(x)
        x.closed()

class Session:
    def __init__(s, hub, out, peer):
        s.hub = hub; s.out = out; s.peer = peer
        s.buf = b''
        s.user = None
        s.guest = False
        s.board = None            # MP board id the player is in
        s.dead = False
        s.closer = None           # transport hook: closes the connection (kick)
        s.ip = ''; s.since = 0; s.last = time.time()         # last: when the client was last heard
        s.ident = ''              # which launcher (mpnet)
        s.pals = []               # friends for this session: ids of guests (and of everybody, for a guest)

    # ---- transport side
    def feed(s, data):
        s.buf += data; s.last = time.time()
        while b'\0' in s.buf:
            raw, s.buf = s.buf.split(b'\0', 1)
            raw = raw.decode('utf-8', 'replace').strip()
            if raw:
                try: s.handle(raw)
                except Exception as e: s.hub.log('mp: error handling', repr(raw[:150]), repr(e))

    def send(s, text):
        if s.hub.debug: s.hub.log('mp >>', s.name(), text[:300])
        s.out(text.encode('utf-8', 'replace') + b'\0')

    def name(s):
        return s.user['name'] if s.user else s.peer

    def closed(s):
        for g in list(s.hub.games.values()):
            try: g.session_closed(s)
            except Exception as e: s.hub.log('mp: game cleanup', repr(e))
        if s.user:
            s.notify_friends('u_cos', **{'o': '0'})
        s.hub.log('mp: disconnected', s.name())

    # ---- parsing
    def not_logged(s, tag): s.hub.log('ignored <%s> from %s: not logged in' % (tag, s.name()))        # a banned name, or a guest where guests are refused

    def handle(s, raw):
        route = ''
        if raw.endswith('#'):
            i = raw.rfind('>')
            route = raw[i + 1:-1]; raw = raw[:i + 1]
        parts = route.split('|') if route else []
        if s.hub.debug: s.hub.log('mp <<', s.name(), raw[:300], 'route=' + route)
        el = parse(raw)
        tag = el.tag
        g = s.hub.games.get(parts[2]) if len(parts) > 2 else None        # the games reuse some names of the commands below ("sp")
        if g and g.handles(s, tag, parts): return g.on_message(s, el, parts, raw) if s.user else s.not_logged(tag)
        fn = getattr(s, 'cmd_' + tag, None)
        if fn: fn(el, parts)
        else:
            handled = False
            for g in list(s.hub.games.values()):
                if g.handles(s, tag, parts):
                    if not s.user: return s.not_logged(tag)
                    g.on_message(s, el, parts, raw); handled = True; break
            if not handled: s.hub.log('mp: unhandled', tag, raw[:200], 'route=' + route)

    # ---- core commands
    def cmd_p(s, el, parts):
        s.send(xml('p', t=PING_SECONDS))

    def cmd_a_lgu(s, el, parts):
        s._guest_login('a_lgu')

    def _guest_login(s, tag, want=None, name=''):
        """name: a FunkeyReborn player without an account here plays under his profile name, for this session (not reserved, nothing is kept)"""
        if s.hub.policy and not s.hub.policy.guest_ok(s): return s.send(xml(tag, r='1', s=SERVICE_ID))
        old = None
        with s.hub.lock:
            others = {x.user['name'].lower(): x for x in list(s.hub.sessions) if getattr(x, 'user', None) and x is not s}
            if name:
                mine = re.compile(re.escape(name) + r'\d*$', re.I)
                old = next((x for x in others.values() if x.guest and s.ident and x.ident == s.ident and mine.match(x.user['name'])), None)
                if old: name = old.user['name']                                      # the same player logs in again: same name
                elif name.lower() in others:                                          # taken by somebody else: Leo2, Leo3...
                    name = next(n for n in ('%s%d' % (name, i) for i in itertools.count(2)) if n.lower() not in others and not s.hub.find_by_name(n))
            n = want if want and ('guest%d' % want) not in others else None
            if n is None: n = s.hub.next_guest; s.hub.next_guest += 1
            s.guest = True
            s.user = {'id': str(900000 + n), 'name': name or 'Guest%d' % n, 'pw': '', 'friends': [], 'status': 0}
        if old:
            s.hub.drop(old)
            if old.closer:
                try: old.closer()
                except OSError: pass
        s.send(xml(tag, r='0', u=s.user['id'], n=s.user['name'], p='', s=SERVICE_ID))
        s.hub.fire_login(s)

    def cmd_a_lru(s, el, parts):
        name = el.get('n', ''); pw = el.get('p', '')
        u = s.hub.find_by_name(name)
        m = re.fullmatch(r'Guest(\d+)', name)
        if m and not pw and not u:
            # the game treats a guest as a registered player once logged in (Angus' Lab needs that); when it reconnects it logs in again
            # with the guest name and an empty password: that is a guest login, not an account
            return s._guest_login('a_lru', int(m.group(1)))
        if pw.startswith('fk-') and not m and NAME_OK.match(name) and (not s.hub.policy or s.hub.policy.login_ok(name, s)):
            # FunkeyReborn's automatic login, with a secret of that installation: a free name becomes his account, friends included
            if not u:
                u = s.hub.register(name, pw, any_name=True)[1]
                if u: s.hub.log('mp: new account', u['name'])
            elif check_pw(u.get('pw', ''), 'local'):                             # account made before the secrets existed
                u['pw'] = hash_pw(pw); s.hub._save_users()
            if not u or not check_pw(u.get('pw', ''), pw): return s._guest_login('a_lru', name=name)      # the name is somebody else's
        if s.hub.auto_register and name:
            # offline single-player: nobody should have to register a unique name just to use the online screens (Angus' Lab...)
            if not u:
                c, nu = s.hub.register(name, pw, any_name=True)
                if nu: u = nu
                else: return s._guest_login('a_lru')
            elif not check_pw(u.get('pw', ''), pw) and not s.hub.online(u['id']):
                return s._guest_login('a_lru')
        if not u and pw == 'local' and NAME_OK.match(name) and not m and (not s.hub.policy or s.hub.policy.login_ok(name, s)):
            return s._guest_login('a_lru', name=name)                     # "local": FunkeyReborn's automatic login, not a registered account
        if s.hub.policy and not s.hub.policy.login_ok(name, s): code = 5
        elif not u: code = 5
        elif not check_pw(u.get('pw', ''), pw): code = 4
        elif s.hub.online(u['id']): code = 1
        else: code = 0
        if code == 0:
            s.user = u; s.guest = False
            if not u.get('pw', '').startswith('pbkdf2$'): u['pw'] = hash_pw(pw); s.hub._save_users()    # upgrade an old account
            s.send(xml('a_lru', r='0', u=u['id'], n=u['name'], p=pw, s=SERVICE_ID))
            s.hub.log('mp: login', u['name'])
            s.hub.fire_login(s)
        else:
            s.hub.log('mp: login refused', name, 'code', code)
            s.send(xml('a_lru', r=str(code), s=SERVICE_ID))

    def _srv(s, tag, **extra):
        s.send(xml(tag, s=SERVICE_ID, xi=s.hub.host, xp=s.hub.port, bi=s.hub.host, bp=s.hub.port, **extra))

    def cmd_a_gsd(s, el, parts): s._srv('a_gsd')
    def cmd_a_gpd(s, el, parts): s._srv('a_gpd', p=el.get('p', ''))
    def cmd_a_gsl(s, el, parts): s.send(xml('a_gsl', r='0'))
    def cmd_a_gfl(s, el, parts): s.send(xml('a_gfl', r='0'))

    # ---- user plugin (accounts, friends)
    def cmd_u_reg(s, el, parts):
        code, u = s.hub.register(el.get('l', ''), el.get('p', ''), q=el.get('sq', ''), a=el.get('sa', ''))
        s.send(xml('u_reg', r=str(code)))
        if u: s.hub.log('mp: new account', u['name'])

    # The client knows the following commands, but no screen of the game sends them (a game mod can).
    def cmd_u_acp(s, el, parts):
        """change the password: l name, o old password, p new password"""
        u = s.hub.find_by_name(el.get('l', '')); new = el.get('p', '')
        if not u or u['id'] == BOT_ID or not u.get('pw') or not check_pw(u['pw'], el.get('o', '')): return s.send(xml('u_acp', r='1'))
        if not new: return s.send(xml('u_acp', r='2'))
        with s.hub.lock: u['pw'] = hash_pw(new); s.hub._save()
        s.send(xml('u_acp', r='0'))

    def cmd_u_gsq(s, el, parts):
        u = s.hub.find_by_name(el.get('l', ''))
        s.send(xml('u_gsq', r='0', sq=u['q']) if u and u.get('q') else xml('u_gsq', r='1'))

    def cmd_u_afp(s, el, parts): s.send(xml('u_afp', r='1'))        # would need e-mail

    def cmd_u_gup(s, el, parts):
        if not s.user: return s.send(xml(el.tag, r='1'))
        s.send(xml(el.tag, r='0', id=s.user['id'], l=s.user['name'], **{k: v for k, v in s.user.get('info', {}).items() if k in PROFILE}))
    cmd_u_gsp = cmd_u_gup

    def cmd_u_sup(s, el, parts):
        if not s.user or s.guest: return s.send(xml('u_sup', r='1'))
        with s.hub.lock:
            s.user['info'] = {k: el.get(k)[:60] for k in PROFILE if el.get(k)}
            if el.get('sq'): s.user['q'] = el.get('sq')[:120]
            s.hub._save()
        s.send(xml('u_sup', r='0'))

    def friend_ids(s): return list(s.user.get('friends', [])) + s.pals

    def buddies(s):
        out = ''
        fl = s.friend_ids()
        if BOT_ID not in fl: fl.insert(0, BOT_ID)
        for fid in fl:
            f = s.hub.person(fid)
            if f: out += xml('buddy', id=f['id'], n=f['name'], s=f.get('status', 0), o=1 if s.hub.online(f['id']) else 0, ph=f.get('phone', 0))
        return out

    def cmd_u_gbl(s, el, parts):
        if not s.user: return s.send(xml('u_gbl', r='1'))
        s.send('<u_gbl r="0">%s</u_gbl>' % s.buddies())
        s.notify_friends('u_cos', **{'o': '1'})

    def cmd_u_ccs(s, el, parts):
        if not s.user: return
        st = el.get('s', '0'); s.user['status'] = int(st) if st.isdigit() else 0
        s.send(xml('u_ccs', s=st, id=s.user['id']))
        s.notify_friends('u_ccs', **{'s': st})

    def cmd_u_cph(s, el, parts):
        if not s.user: return
        ph = el.get('ph', '0'); s.user['phone'] = int(ph) if ph.isdigit() else 0
        s.send(xml('u_cph', ph=s.user['phone'], id=s.user['id']))
        s.notify_friends('u_cph', u=s.user['id'], ph=s.user['phone'])      # the game reads the friend's id in "u"

    def cmd_u_spm(s, el, parts):
        """private message to a friend: the sender gets an acknowledgement, the friend (if online) the same element"""
        if not s.user: return
        a = {'r': '0', 'm': el.get('m', ''), 't': el.get('t', ''), 'f': el.get('f', s.user['id'])}
        s.send(xml('u_spm', **a))
        x = s.hub.online(a['t'])
        if x and x is not s: x.send(xml('u_spm', **a))

    def notify_friends(me, tag, **a):
        if not me.user: return
        for fid in me.friend_ids():
            x = me.hub.online(fid)
            if x: x.send(xml(tag, id=me.user['id'], **a))

    # ---- friends (local game: adding a friend is accepted at once, both ways)
    def _befriend(s, other):
        x = s.hub.online(other['id'])
        if s.guest or (x and x.guest):                                   # a guest is not kept on the server: friends until one of them leaves
            for a, b in ((s, other['id']), (x, s.user['id'])):
                if a and a is not s.hub.bot and b != BOT_ID and b not in a.friend_ids(): a.pals.append(b)
            return
        for a, b in ((s.user, other), (other, s.user)):
            if b['id'] != BOT_ID and a['id'] != BOT_ID and b['id'] not in a.setdefault('friends', []):
                a['friends'].append(b['id'])
        s.hub._save_users()

    def cmd_u_abd(s, el, parts):
        n = el.get('n', '').strip().lower()
        t = s.hub.person(el.get('b', '')) or s.hub.find_by_name(n) or next((x.user for x in list(s.hub.sessions) if x.user and x.user['name'].lower() == n), None)
        if not s.user or not t or t['id'] == s.user['id'] or (s.guest and not s.hub.online(t['id'])):
            return s.send(xml('u_abd', r='1', b=el.get('b', ''), n=el.get('n', '')))
        s._befriend(t)
        x = s.hub.online(t['id'])
        def card(u, on): return xml('u_abd', r='0', b=u['id'], n=u['name'], o=int(bool(on)), s=u.get('status', 0), ph=u.get('phone', 0))
        s.send(card(t, x))                                        # with the online state: without it the new friend looks offline
        if x and x is not s.hub.bot: x.send(card(s.user, True))

    def cmd_u_abr(s, el, parts): pass          # no request/answer step: adding is automatic

    def cmd_u_dbd(s, el, parts):
        b = el.get('b', '')
        if s.user and b in s.pals:
            s.pals.remove(b); x = s.hub.online(b)
            if x and s.user['id'] in x.pals: x.pals.remove(s.user['id'])
        elif s.user and b in s.user.get('friends', []):
            s.user['friends'].remove(b)
            o = s.hub.users.get(b)
            if o and s.user['id'] in o.get('friends', []): o['friends'].remove(s.user['id'])
            s.hub._save_users()
        s.send(xml('u_dbd', r='0', b=b))

    def cmd_u_dbr(s, el, parts): pass
    def cmd_u_fbd(s, el, parts): s.send(xml('u_fbd', r='0', b=el.get('b', '')))
    def cmd_u_cos(s, el, parts): s.send(xml('u_cos', r='0'))

    def cmd_u_gul(s, el, parts):
        u = s.hub.find_by_name(el.get('l', ''))
        s.send(xml('u_gul', r='0' if u else '1', **({'id': u['id'], 'n': u['name']} if u else {})))

    def cmd_u_gfl(s, el, parts): s.send(xml('u_gfl', r='0'))

    # invitations: f = who invites, t = who is invited, in the question and in the answer alike
    def cmd_u_inv(s, el, parts):
        x = s.hub.online(el.get('t', '')); a = dict(el.attrib); a['f'] = s.user['id']
        if x: x.send(xml('u_inv', **a))
        else: a['a'] = '2'; s.send(xml('u_inr', **a))                     # busy

    def cmd_u_inr(s, el, parts):
        x = s.hub.online(el.get('f', ''))
        if x:
            a = dict(el.attrib); a['t'] = s.user['id']
            x.send(xml('u_inr', **a))

    # ---- galaxy plugin (7): the online copy of the profile.  Answers are <h7_0><..../></h7_0>
    def plugin_reply(s, pid, bid, inner):
        s.send('<h%s_%s>%s</h%s_%s>' % (pid, bid, inner, pid, bid))

    def _pdir(s):
        d = os.path.join(s.hub.dir, 'profiles', s.user['name'].lower()); os.makedirs(d, exist_ok=True); return d

    def cmd_lpv(s, el, parts):
        v = ''
        try:
            if s.user and not s.guest:
                m = re.search(r'sid="(\d+)"', open(os.path.join(s._pdir(), 'profile'), encoding='utf-8').read(2000))
                if m: v = m.group(1)
        except Exception: pass
        s.plugin_reply(7, 0, xml('lpv', v=v) if v else '<lpv/>')

    def cmd_lp(s, el, parts):
        """load the whole profile in one answer"""
        try: txt = open(os.path.join(s._pdir(), 'profile'), encoding='utf-8').read() if s.user and not s.guest else ''
        except OSError: txt = ''
        s.send('<h7_0>%s</h7_0>' % txt)

    def cmd_gls(s, el, parts):
        """leaderboard statistics of the player: id=1 games played (profile/statistics/games), id=2 loot (profile/menu/items)"""
        cat = el.get('id', '1'); recs = ''
        try:
            root = ET.fromstring(open(os.path.join(s._pdir(), 'profile'), encoding='utf-8').read()) if s.user and not s.guest else None
            if root is not None and cat == '1':
                for g in root.findall('./statistics/games/*'): recs += xml('record', id=g.get('id', ''), sp=g.get('count', '0'))
            elif root is not None and cat == '2':
                for i in root.findall('./menu/items/*'): recs += xml('record', id=i.get('id', ''), c=i.get('total', '0'))
        except (OSError, ET.ParseError): pass
        s.plugin_reply(7, 0, '<gls id=%s><records id=%s>%s</records></gls>' % (q(cat), q(cat), recs))

    def cmd_vsu(s, el, parts): s.plugin_reply(7, 0, xml('vsu', id='0'))

    def cmd_sp(s, el, parts):
        vals = list(el.attrib.values())
        try: n = int(vals[0])
        except Exception: n = 0
        s.save_state = {'left': n, 'data': ''}
        s.plugin_reply(7, 0, '<rr/>')

    def cmd_spp(s, el, parts):
        st = getattr(s, 'save_state', None); vals = list(el.attrib.values())
        if not st or not s.user or s.guest or not vals: return s.plugin_reply(7, 0, '<sp/>')
        import html
        st['data'] = vals[0] + st['data']
        if st['left'] > 1:
            st['left'] -= 1; return s.plugin_reply(7, 0, '<rr/>')
        s.save_state = None
        try:
            text = html.unescape(st['data']); ET.fromstring(text)
            m = re.search(r'sid="(\d+)"', text[:2000]); nxt = str(int(m.group(1)) + 1) if m else '1'
            text = fairplay.with_sid(text, int(nxt))
            path = os.path.join(s._pdir(), 'profile')
            if fairplay.on(s.hub):
                try:
                    with open(path, encoding='utf-8') as f: old = f.read()
                except OSError: old = None
                ok, keep, why = fairplay.check(s.hub, s._pdir(), old, text)
                if not ok:
                    s.hub.log('fair play: save of', s.user['name'], 'refused -', why)
                    text = fairplay.with_sid(keep, int(nxt) + 1)        # above the player's: his game loads it back
            open(path, 'w', encoding='utf-8').write(text)
            s.plugin_reply(7, 0, xml('sp', v=nxt))
        except Exception as e:
            s.hub.log('mp: profile save failed', repr(e)); s.plugin_reply(7, 0, '<sp/>')

class Game:
    """base class of a multiplayer game plugin"""
    def handles(s, sess, tag, parts): return False
    def on_message(s, sess, el, parts, raw): pass
    def session_closed(s, sess): pass

class BotSession:
    """FunkeyBot: a friend that is always online.  Plays Lillytadd; the other games need a real opponent."""
    plays = True
    def __init__(s, hub):
        s.hub = hub; s.guest = False
        s.user = {'id': BOT_ID, 'name': BOT_NAME, 'pw': '', 'friends': [], 'status': 0}
    def name(s): return BOT_NAME
    def send(s, text):
        try: el = ET.fromstring(text.rstrip('\0'))
        except Exception: return
        if el.tag != 'u_inv': return
        me = s.hub.online(el.get('f', ''))
        if not me: return
        g = s.hub.games.get(el.get('p', '')); bot_game = hasattr(g, 'bot_joined')
        a = dict(el.attrib)
        a['a'] = '4' if isinstance(g, MPGame) and not bot_game else '1'        # 4: does not want to play
        me.send(xml('u_inr', **a))
        if bot_game: g.bot_joined(me, el.get('bid', ''), el.get('av', ''))

from trunk import Trunk
from chat import Chat
from mpgames import MPGame, GAMES
