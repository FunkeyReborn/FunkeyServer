"""Gifts of the admin to a player: coins, coconuts, items, familiars of Angus' Lab, a message.

The profile belongs to the game of the player, so the server only sends what to add; the game (ModAPI.gifts in core/src/core.as) adds it, saves and
answers.  A gift for a player who is away waits here until he comes back.  Only games with FunkeyReborn answer: another launcher ignores the message.

  game -> server   <gvhi/>  I can receive gifts          <gvok id=""/>  received and saved
  server -> game   <gv id="" c="coins" n="coconuts" i="61d:2,78c:1" all="1" f="80036a" t="message"/>
"""
import json, os, re, secrets, threading

import fairplay

PID = '13'
MAX_COINS = 10_000_000
MAX_LIST = 60
MAX_WAITING = 50


def q(v): return '"' + str(v).replace('&', '&amp;').replace('"', '&quot;').replace('<', '&lt;') + '"'


def clean(b):
    """checks what the panel sends -> the gift; ValueError says what is wrong"""
    g = {}
    for k in ('coins', 'coconuts'):
        v = b.get(k, 0)
        if type(v) is not int or not 0 <= v <= MAX_COINS: raise ValueError('%s: 0 to %d' % (k, MAX_COINS))
        if v: g[k] = v
    items = b.get('items', [])
    if not isinstance(items, list) or len(items) > MAX_LIST: raise ValueError('items: %d at most' % MAX_LIST)
    out = []
    for x in items:
        if not isinstance(x, list) or len(x) != 2 or not isinstance(x[0], str) or not re.fullmatch(r'\d{1,6}[a-z]{0,3}', x[0]): raise ValueError('unknown item')
        if type(x[1]) is not int or not 1 <= x[1] <= 99: raise ValueError('items: 1 to 99 of each')
        out.append(x)
    if out: g['items'] = out
    fam = b.get('familiars', [])
    if not isinstance(fam, list) or len(fam) > MAX_LIST or not all(isinstance(x, str) and re.fullmatch(r'\d{1,6}[a-z]', x) for x in fam): raise ValueError('unknown familiar')
    if fam: g['familiars'] = fam
    if b.get('all') is True: g['all'] = True
    t = b.get('text', '')
    if not isinstance(t, str) or len(t) > 200: raise ValueError('message: 200 characters at most')
    t = re.sub(r'[\x00-\x1f\x7f]', ' ', t).strip()
    if t: g['text'] = t
    if not g: raise ValueError('nothing to give')
    return g


class Gifts:
    """a Game plugin (see mpserver.Game)"""
    def __init__(s, hub):
        s.hub = hub; s.path = os.path.join(hub.dir, 'gifts.json'); s.lock = threading.RLock(); s.wait = {}
        try:
            with open(s.path, encoding='utf-8') as f: s.wait = {str(k): v for k, v in json.load(f).items() if isinstance(v, list)}
        except (OSError, ValueError, AttributeError): pass

    def _save(s):
        tmp = s.path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f: json.dump(s.wait, f)
        os.replace(tmp, s.path)

    def _list(s, sess): return sess.__dict__.setdefault('gifts', []) if sess.guest else s.wait.get(sess.user['id'], [])

    def _send(s, sess, g):
        a = {'id': g['id'], 'c': g.get('coins', ''), 'n': g.get('coconuts', ''), 'i': ','.join('%s:%d' % tuple(x) for x in g.get('items', [])),
             'all': '1' if g.get('all') else '', 'f': ','.join(g.get('familiars', [])), 't': g.get('text', '')}
        sess.send('<h13_0><gv %s/></h13_0>' % ' '.join('%s=%s' % (k, q(v)) for k, v in a.items() if v != ''))

    def give(s, uid, gift):
        """gift: what clean() returned -> 'sent' or 'waiting'"""
        gift = {'id': secrets.token_hex(6), **gift}; here = [x for x in list(s.hub.sessions) if x.user and x.user['id'] == uid]
        with s.lock:
            if here and here[0].guest: box = here[0].__dict__.setdefault('gifts', [])
            elif uid in s.hub.users: box = s.wait.setdefault(uid, [])
            else: raise ValueError('this player has left')
            if len(box) >= MAX_WAITING: raise ValueError('%d gifts are already waiting for this player' % MAX_WAITING)
            box.append(gift)
            if not (here and here[0].guest): s._save()
        ready = [x for x in here if getattr(x, 'can_gift', False)]
        for x in ready[:1]: s._send(x, gift)
        return 'sent' if ready else 'waiting'

    def waiting(s, uid): return len(s.wait.get(uid, []))
    def forget(s, uid):
        with s.lock:
            if s.wait.pop(uid, None) is not None: s._save()

    # ---- plugin side
    def handles(s, sess, tag, parts): return tag in ('gvhi', 'gvok') and (len(parts) < 3 or parts[2] in (PID, ''))
    def on_message(s, sess, el, parts, raw):
        with s.lock:
            box = s._list(sess)
            if el.tag == 'gvhi':
                sess.can_gift = True
                for g in list(box): s._send(sess, g)
                return
            keep = [g for g in box if g['id'] != el.get('id')]
            if len(keep) == len(box): return
            for g in box:
                if g['id'] == el.get('id') and not sess.guest:
                    fairplay.allow(sess._pdir(), g.get('coins', 0), g.get('coconuts', 0),
                                   sum(n for _, n in g.get('items', [])) + (10000 if g.get('all') else 0), len(g.get('familiars', [])))
            if sess.guest: sess.gifts = keep
            else:
                if keep: s.wait[sess.user['id']] = keep
                else: s.wait.pop(sess.user['id'], None)
                s._save()
        s.hub.log('gift received by', sess.name())
    def session_closed(s, sess): pass
