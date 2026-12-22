"""FunkeyReborn local multiplayer server (Arkone protocol) - pure Python, no dependency.

The game talks to its "Arkone" servers with an XMLSocket: XML messages ended by a NUL byte.
A client message looks like  <xml .../>SID|BID|PID|#  (routing part after the XML), the server answers
plain XML + NUL.  The format was taken from the game's own code and from the Terra emulator.

This module knows nothing about HTTP or Ruffle: a transport (websocket in launcher.py, or a raw TCP
listener) creates a Session per connection, feeds it the bytes it receives and sends what the session
pushes through its `out` callback.

Accounts (the "unique Funkey name") live in <datadir>/users.json.
"""
import os, json, re, threading, time, itertools, random, hashlib, hmac
import xml.etree.ElementTree as ET
from xml.sax.saxutils import quoteattr

BOT_ID = '1000'
BOT_NAME = 'FunkeyBot'
SERVICE_ID = '1'
PING_SECONDS = '30'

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
        s.bot = BotSession(s)
        s.users[BOT_ID] = s.bot.user
        s.next_id = max(s.next_id, 1000)
        s.games['12'] = Dominoes(s)
        s.games['10'] = Trunk(s)
        s.games['2'] = Chat(s)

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

    def register(s, name, pw, any_name=False, **extra):
        """-> (code, user).  0 ok, 1 name already taken, 2 bad name.  any_name: profile names of the local game (short, spaces, accents)"""
        name = (name or '').strip()
        if any_name: ok = re.match(r"^\w[\w .'\-]{0,23}$", name) and not re.fullmatch(r'(?i)guest\d+', name)
        else: ok = re.match(r'^[A-Za-z0-9_\-]{3,16}$', name)
        if not ok: return 2, None
        with s.lock:
            if s.find_by_name(name): return 1, None
            s.next_id += 1
            u = {'id': str(s.next_id), 'name': name, 'pw': hash_pw(pw), 'friends': [], 'status': 0}
            u.update(extra)
            s.users[u['id']] = u; s._save()
            return 0, u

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
        s.ip = ''; s.since = 0

    # ---- transport side
    def feed(s, data):
        s.buf += data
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
        if s.user and not s.guest:
            s.notify_friends('u_cos', **{'o': '0'})
        s.hub.log('mp: disconnected', s.name())

    # ---- parsing
    def handle(s, raw):
        route = ''
        if raw.endswith('#'):
            i = raw.rfind('>')
            route = raw[i + 1:-1]; raw = raw[:i + 1]
        parts = route.split('|') if route else []
        if s.hub.debug: s.hub.log('mp <<', s.name(), raw[:300], 'route=' + route)
        el = ET.fromstring(raw)
        tag = el.tag
        fn = getattr(s, 'cmd_' + tag, None)
        if fn: fn(el, parts)
        else:
            handled = False
            for g in list(s.hub.games.values()):
                if g.handles(s, tag, parts):
                    g.on_message(s, el, parts, raw); handled = True; break
            if not handled: s.hub.log('mp: unhandled', tag, raw[:200], 'route=' + route)

    # ---- core commands
    def cmd_p(s, el, parts):
        s.send(xml('p', t=PING_SECONDS))

    def cmd_a_lgu(s, el, parts):
        s._guest_login('a_lgu')

    def _guest_login(s, tag, want=None):
        if s.hub.policy and not s.hub.policy.guest_ok(s): return s.send(xml(tag, r='1', s=SERVICE_ID))
        with s.hub.lock:
            taken = {x.user['name'] for x in list(s.hub.sessions) if getattr(x, 'user', None) and x is not s}
            n = want if want and ('Guest%d' % want) not in taken else None
            if n is None: n = s.hub.next_guest; s.hub.next_guest += 1
        s.guest = True
        s.user = {'id': str(900000 + n), 'name': 'Guest%d' % n, 'pw': '', 'friends': [], 'status': 0}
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
        if s.hub.auto_register and name:
            # offline single-player: nobody should have to register a unique name just to use the online screens (Angus' Lab...)
            if not u:
                c, nu = s.hub.register(name, pw, any_name=True)
                if nu: u = nu
                else: return s._guest_login('a_lru')
            elif not check_pw(u.get('pw', ''), pw) and not s.hub.online(u['id']):
                return s._guest_login('a_lru')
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
        code, u = s.hub.register(el.get('l', ''), el.get('p', ''), q=el.get('sq', ''), a=el.get('a', ''))
        s.send(xml('u_reg', r=str(code)))
        if u: s.hub.log('mp: new account', u['name'])

    def buddies(s):
        out = ''
        fl = list(s.user.get('friends', []))
        if BOT_ID not in fl: fl.insert(0, BOT_ID)
        for fid in fl:
            f = s.hub.users.get(fid)
            if f: out += xml('buddy', id=f['id'], n=f['name'], s=f.get('status', 0), o=1 if s.hub.online(f['id']) else 0, ph=f.get('phone', 0))
        return out

    def cmd_u_gbl(s, el, parts):
        if not s.user: return s.send(xml('u_gbl', r='1'))
        s.send('<u_gbl r="0">%s</u_gbl>' % s.buddies())
        if not s.guest: s.notify_friends('u_cos', **{'o': '1'})

    def cmd_u_ccs(s, el, parts):
        if not s.user: return
        st = el.get('s', '0'); s.user['status'] = int(st) if st.isdigit() else 0
        s.send(xml('u_ccs', s=st, id=s.user['id']))
        s.notify_friends('u_ccs', **{'s': st})

    def cmd_u_cph(s, el, parts):
        if not s.user: return
        ph = el.get('ph', '0'); s.user['phone'] = int(ph) if ph.isdigit() else 0
        s.send(xml('u_cph', ph=s.user['phone'], id=s.user['id']))
        s.notify_friends('u_cph', ph=s.user['phone'])

    def cmd_u_spm(s, el, parts):
        """private message to a friend: the sender gets an acknowledgement, the friend (if online) the same element"""
        if not s.user: return
        a = {'r': '0', 'm': el.get('m', ''), 't': el.get('t', ''), 'f': el.get('f', s.user['id'])}
        s.send(xml('u_spm', **a))
        x = s.hub.online(a['t'])
        if x and x is not s: x.send(xml('u_spm', **a))

    def notify_friends(me, tag, **a):
        if not me.user: return
        for fid in me.user.get('friends', []):
            x = me.hub.online(fid)
            if x: x.send(xml(tag, id=me.user['id'], **a))

    # ---- friends (local game: adding a friend is accepted at once, both ways)
    def _befriend(s, other):
        for a, b in ((s.user, other), (other, s.user)):
            if b['id'] != BOT_ID and a['id'] != BOT_ID and b['id'] not in a.setdefault('friends', []):
                a['friends'].append(b['id'])
        s.hub._save_users()

    def cmd_u_abd(s, el, parts):
        t = s.hub.users.get(el.get('b', '')) or s.hub.find_by_name(el.get('n', ''))
        if not s.user or s.guest or not t or t['id'] == s.user['id']:
            return s.send(xml('u_abd', r='1', b=el.get('b', ''), n=el.get('n', '')))
        s._befriend(t)
        s.send(xml('u_abd', r='0', b=t['id'], n=t['name']))
        x = s.hub.online(t['id'])
        if x and x is not s.hub.bot: x.send(xml('u_abd', r='0', b=s.user['id'], n=s.user['name']))

    def cmd_u_abr(s, el, parts): pass          # no request/answer step: adding is automatic

    def cmd_u_dbd(s, el, parts):
        b = el.get('b', '')
        if s.user and b in s.user.get('friends', []):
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

    def cmd_u_inv(s, el, parts):
        x = s.hub.online(el.get('t', ''))
        if not x: return s.send(xml('u_inr', f=el.get('t', ''), t=s.user['id'], a='2', p=el.get('p', '')))
        a = dict(el.attrib); a['f'] = s.user['id']
        x.send(xml('u_inv', **a))

    def cmd_u_inr(s, el, parts):
        x = s.hub.online(el.get('t', ''))
        if x:
            a = dict(el.attrib); a['f'] = s.user['id']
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
            text = re.sub(r'sid="\d+"', 'sid="%s"' % nxt, text, 1) if m else re.sub(r'<profile ', '<profile sid="%s" ' % nxt, text, 1)
            open(os.path.join(s._pdir(), 'profile'), 'w', encoding='utf-8').write(text)
            s.plugin_reply(7, 0, xml('sp', v=nxt))
        except Exception as e:
            s.hub.log('mp: profile save failed', repr(e)); s.plugin_reply(7, 0, '<sp/>')

class Game:
    """base class of a multiplayer game plugin"""
    def handles(s, sess, tag, parts): return False
    def on_message(s, sess, el, parts, raw): pass
    def session_closed(s, sess): pass

class BotSession:
    """FunkeyBot: a friend that is always online and accepts every invitation."""
    def __init__(s, hub):
        s.hub = hub; s.guest = False
        s.user = {'id': BOT_ID, 'name': BOT_NAME, 'pw': '', 'friends': [], 'status': 0}
    def send(s, text):
        try: el = ET.fromstring(text.rstrip('\0'))
        except Exception: return
        if el.tag == 'u_inv':
            me = s.hub.online(el.get('f', ''))
            if not me: return
            a = dict(el.attrib); a['f'] = BOT_ID; a['t'] = el.get('f', ''); a['a'] = '1'
            me.send(xml('u_inr', **a))
            g = s.hub.games.get('12')
            if g: g.bot_joined(me, el.get('bid', ''), el.get('av', ''))

from trunk import Trunk
from chat import Chat

BONES = [(a, b) for a in range(7) for b in range(a, 7)]       # id = index, double-six set

class Dominoes(Game):
    """Server side of Lillytadd (games/Dominoes.swf): the server is the referee.  The opponent is always FunkeyBot."""
    TAGS = ('jn', 'rp', 'rt', 'mv', 'pa', 'lv', 'ms', 'fp')
    def __init__(s, hub):
        s.hub = hub; s.boards = {}
    def handles(s, sess, tag, parts):
        return tag in s.TAGS and (len(parts) < 3 or parts[2] in ('12', ''))
    def session_closed(s, sess):
        for k in [k for k, b in s.boards.items() if b['p'] is sess]: s.boards.pop(k, None)

    def send(me, sess, tag, parts, **a):
        pid = parts[2] if len(parts) > 2 and parts[2] else '12'
        ping = parts[3] if len(parts) > 3 and parts[3] else '0'
        sess.send('<h%s_%s>%s</h%s_%s>' % (pid, ping, xml(tag, **a), pid, ping))

    def on_message(s, sess, el, parts, raw):
        t = el.tag; bid = el.get('bid', '')
        if t == 'jn':
            s.boards[bid] = {'p': sess, 'parts': parts, 'pr': el.get('pr', ''), 'round': 0, 'wait': True}
            return s.send(sess, 'jn', parts, r='0', bid=bid)
        b = s.boards.get(bid) or next((x for x in s.boards.values() if x['p'] is sess), None)
        if not b: return s.hub.log('mp: dominoes: no board for', raw[:120])
        b['parts'] = parts
        if t == 'rp': s.deal(sess, b)
        elif t == 'mv': s.player_move(sess, b, el)
        elif t == 'pa': s.player_pass(sess, b)
        elif t == 'lv': s.boards.pop(bid, None)
        elif t == 'rt': s.maybe_bot(sess, b)

    def bot_joined(s, sess, bid, av):
        b = s.boards.get(bid) or next((x for x in s.boards.values() if x['p'] is sess), None)
        if not b: return
        b['wait'] = False
        s.send(sess, 'oj', b['parts'], n=BOT_ID, pr=av or b['pr'])

    # ---- game logic
    def deal(s, sess, b):
        if b['round'] >= 4: return
        b['round'] += 1
        ids = list(range(28)); random.shuffle(ids)
        b['hand'] = ids[:7]; b['bot'] = ids[7:14]; b['yard'] = ids[14:]
        b['ends'] = None; b['skips'] = 0
        # whoever has the highest double starts
        def hd(h): return max([BONES[i][0] for i in h if BONES[i][0] == BONES[i][1]] or [-1])
        b['turn'] = 'me' if hd(b['hand']) >= hd(b['bot']) else 'bot'
        s.send(sess, 'sd', b['parts'], b=','.join(map(str, b['hand'])))
        s.send(sess, 'sg', b['parts'], p=sess.user['id'], t='30')
        s.send(sess, 'nt', b['parts'], p=sess.user['id'] if b['turn'] == 'me' else BOT_ID)
        if b['turn'] == 'bot': s.bot_play(sess, b)

    def playable(s, hand, ends):
        if ends is None: return list(hand)
        return [i for i in hand if ends[0] in BONES[i] or ends[1] in BONES[i]]

    def place(s, b, i, left):
        x, y = BONES[i]
        if b['ends'] is None: b['ends'] = [x, y]; return True
        e = 0 if left else 1
        v = b['ends'][e]
        if v == x: b['ends'][e] = y
        elif v == y: b['ends'][e] = x
        else: return False
        return True

    def player_move(s, sess, b, el):
        i = int(el.get('b', '-1')); left = el.get('s', '') in ('1', 'true', 'True')
        if i not in b['hand']: return
        if b['ends'] is not None and not s.place(b, i, left):
            if not s.place(b, i, not left): return
        elif b['ends'] is None: s.place(b, i, left)
        b['hand'].remove(i); b['skips'] = 0
        if not b['hand']: return s.end_round(sess, b)
        b['turn'] = 'bot'
        s.send(sess, 'nt', b['parts'], p=BOT_ID)
        s.bot_play(sess, b)

    def player_pass(s, sess, b):
        if b['yard'] and not s.playable(b['hand'], b['ends']):
            n = b['yard'].pop(); b['hand'].append(n)
            return s.send(sess, 'nb', b['parts'], b=str(n))
        b['skips'] += 1
        if b['skips'] >= 2: return s.end_round(sess, b)
        b['turn'] = 'bot'
        s.send(sess, 'nt', b['parts'], p=BOT_ID)
        s.bot_play(sess, b)

    def maybe_bot(s, sess, b): pass

    def bot_play(s, sess, b):
        while True:
            ok = s.playable(b['bot'], b['ends'])
            if not ok and b['yard']:
                n = b['yard'].pop(); b['bot'].append(n)
                s.send(sess, 'br', b['parts'], n='1'); continue
            break
        if ok:
            i = max(ok, key=lambda k: BONES[k][0] + BONES[k][1])
            left = False
            if b['ends'] is not None:
                x, y = BONES[i]
                left = (b['ends'][0] in (x, y)) and not (b['ends'][1] in (x, y) and random.random() < .5)
            s.place(b, i, left); b['bot'].remove(i); b['skips'] = 0
            s.send(sess, 'mv', b['parts'], b=str(i), s='1' if left else '0', p=BOT_ID)
            if not b['bot']: return s.end_round(sess, b)
        else:
            b['skips'] += 1
            if b['skips'] >= 2: return s.end_round(sess, b)
        b['turn'] = 'me'
        s.send(sess, 'nt', b['parts'], p=sess.user['id'])

    def end_round(s, sess, b):
        s.send(sess, 'ed', b['parts'], o=str(sum(BONES[i][0] + BONES[i][1] for i in b['bot'])) if False else str(len(b['bot'])))
        if b['round'] >= 4: s.send(sess, 'go', b['parts'], r='0')

