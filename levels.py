"""Games made by the players (Ace and Mulch, "Funkey Tools"): kept, shared, rated and searched on the server.

Mattel's web service for this closed in January 2011. The game still sends its requests (class connect.CCommUgg); this module
answers them. It knows nothing about sockets: the launcher calls `Levels.handle()` directly for its own local server, and
mpnet carries the same call to a server on the network.

    <folder>/index.json          names, authors, ratings, number of plays
    <folder>/<id>.xml            the game itself (<level_data>...</level_data>)
    <folder>/<id>.jpg            its picture (260x200)
"""
import json, os, random, re, threading, time
import xml.etree.ElementTree as ET

TAGS = ('add_level', 'save_level', 'del_level', 'get_level', 'get_level_info', 'end_level', 'get_coins', 'get_sh_levels', 'get_top', 'search', 'load_tn')
OK, NOT_ALLOWED, BAD, NAME_TAKEN, NOT_FOUND, FAILED, TOO_MANY = 0, 1, 2, 3, 4, 6, 7      # texts: ugg_error_<n> of messages.rdf
MAX_SHARED = 10                       # "You can't save more than 10 games."
MAX_LEVEL = 1 << 20                   # bytes of one game
MAX_PICTURE = 300 << 10
MAX_ELEMENTS = 5000
COINS_PER_PLAYER = 10                 # for the author, the first time somebody else plays one of the shared games
NAME = re.compile(r'[A-Za-z0-9]{1,20}\Z')          # what the editor lets the player type
KIND = re.compile(r'[A-Z0-9_]{1,20}\Z')            # RECYCLE, BOMBER


def picture_ok(b):
    return isinstance(b, bytes) and b[:3] == b'\xff\xd8\xff' and len(b) <= MAX_PICTURE


class Levels:
    def __init__(s, folder, log=print):
        s.dir = folder; s.log = log; s.lock = threading.RLock(); s.d = {'next': 1, 'levels': {}, 'coins': {}}
        try:
            with open(s._p('index.json'), encoding='utf-8') as f: d = json.load(f)
            if isinstance(d, dict) and isinstance(d.get('levels'), dict): s.d.update(d)
        except FileNotFoundError: pass
        except (OSError, ValueError) as e:
            log('levels: index.json is not readable, it is kept as index.broken.json', repr(e))
            try: os.replace(s._p('index.json'), s._p('index.broken.json'))
            except OSError: pass
            s.d['next'] = 1 + max([int(m.group(1)) for m in (re.fullmatch(r'(\d+)\.xml', n) for n in s._files()) if m] or [0])

    def _p(s, name): return os.path.join(s.dir, name)
    def _files(s):
        try: return os.listdir(s.dir)
        except OSError: return []
    def _write(s, name, data):
        os.makedirs(s.dir, exist_ok=True); tmp = s._p(name + '.tmp')
        with open(tmp, 'wb') as f: f.write(data)
        os.replace(tmp, s._p(name))
    def _save(s): s._write('index.json', json.dumps(s.d, indent=1).encode('utf-8'))

    # ------------------------------------------------------------ reading
    @staticmethod
    def rating(l):
        r = l['rates'].values(); return int(sum(r) / len(r) + 0.5) if r else 0
    def _node(s, l, pos=0):
        a = {'id': l['id'], 'n': l['n'], 'un': l['un'], 'ver': l['ver'], 'v': l['v'], 'r': s.rating(l), 'tnurl': '__lvl/%s_%s.jpg' % (l['id'], l['ver'])}
        if pos: a['pos'] = pos
        return ET.Element('level', {k: str(v) for k, v in a.items()})
    def _of(s, gn): return [l for l in s.d['levels'].values() if l['gn'] == gn]
    def picture(s, lid):
        if not re.fullmatch(r'\d+', str(lid)): return None
        try:
            with open(s._p('%s.jpg' % lid), 'rb') as f: return f.read()
        except OSError: return None
    def listing(s):
        with s.lock: return [{'id': l['id'], 'name': l['n'], 'author': l['un'], 'game': l['gn'], 'plays': l['v'], 'rating': s.rating(l), 'votes': len(l['rates']), 'updated': l['updated']} for l in s.d['levels'].values()]

    def remove(s, lid):
        with s.lock:
            if s.d['levels'].pop(str(lid), None) is None: return False
            s._save()
            for e in ('.xml', '.jpg'):
                try: os.remove(s._p('%s%s' % (lid, e)))
                except OSError: pass
            return True

    # ------------------------------------------------------------ requests of the game
    def handle(s, el, owner, name, picture=None):
        """el: the request; owner: who asks ('' = nobody is logged in), always given by the server, never read in the request;
        name: the name shown to the others. -> the answer (an element of the same name, r = 0 or the number of an error text)"""
        out = ET.Element(el.tag)
        try:
            with s.lock: r = getattr(s, '_' + el.tag)(el, out, owner, name, picture) if el.tag in TAGS else BAD
        except (OSError, ValueError, KeyError) as e:
            s.log('levels: %s failed' % el.tag, repr(e)); r = FAILED if el.tag == 'save_level' else BAD
        if r:
            for c in list(out): out.remove(c)
        out.set('r', str(r or OK)); return out

    def _mine(s, el, owner):
        l = s.d['levels'].get(el.get('id', '')); return l if l and owner and l['uid'] == owner else None

    def _free(s, gn, n, but=None):
        return not any(l['n'].lower() == n.lower() and l is not but for l in s._of(gn))

    def _check(s, el, owner):
        if not owner: return NOT_ALLOWED
        return OK if KIND.match(el.get('gn', '')) and NAME.match(el.get('n', '')) else BAD

    def _add_level(s, el, out, owner, name, picture):               # "is this name free?", sent before the first save_level
        return s._check(el, owner) or (OK if s._free(el.get('gn'), el.get('n')) else NAME_TAKEN)

    def _save_level(s, el, out, owner, name, picture):
        bad = s._check(el, owner)
        if bad: return bad
        data = el.find('level_data')
        if data is None or not len(data) or sum(1 for _ in data.iter()) > MAX_ELEMENTS: return FAILED
        raw = ET.tostring(data, encoding='utf-8')
        if len(raw) > MAX_LEVEL: return FAILED
        gn, n = el.get('gn'), el.get('n'); now = int(time.time())
        if el.get('id', '0') in ('', '0'):
            if not s._free(gn, n): return NAME_TAKEN
            if sum(l['uid'] == owner for l in s._of(gn)) >= MAX_SHARED: return TOO_MANY
            lid = str(s.d['next']); s.d['next'] += 1
            l = {'id': lid, 'gn': gn, 'uid': owner, 'ver': 0, 'created': now, 'v': 0, 'rates': {}, 'seen': []}
        else:
            l = s._mine(el, owner)
            if not l or l['gn'] != gn: return NOT_FOUND
            if not s._free(gn, n, l): return NAME_TAKEN
        s._write(l['id'] + '.xml', raw)
        if picture_ok(picture): s._write(l['id'] + '.jpg', picture)
        l.update(n=n, un=name, ver=l['ver'] + 1, updated=now); s.d['levels'][l['id']] = l; s._save()
        out.set('id', l['id']); out.set('ver', str(l['ver'])); out.set('lcnt', str(sum(x['uid'] == owner for x in s._of(gn))))

    def _del_level(s, el, out, owner, name, picture):
        l = s._mine(el, owner)
        if l: s.remove(l['id'])                                     # already gone: the player wants it gone too
        elif el.get('id') in s.d['levels']: return NOT_ALLOWED

    def _get_level(s, el, out, owner, name, picture):
        l = s.d['levels'].get(el.get('id', ''))
        if not l: return NOT_FOUND
        out.append(ET.parse(s._p(l['id'] + '.xml')).getroot())

    def _get_level_info(s, el, out, owner, name, picture):
        l = s.d['levels'].get(el.get('id', ''))
        if not l: return NOT_FOUND
        out.append(s._node(l))

    def _end_level(s, el, out, owner, name, picture):
        """somebody finished (end=1) or left (end=0) a shared game; rat = 1-5 stars, 0 = no opinion"""
        l = s.d['levels'].get(el.get('id', ''))
        if not l or not owner or l['uid'] == owner: return OK        # a game of one's own: no plays, no stars
        rat = int(el.get('rat') or 0); l['v'] += 1
        if 1 <= rat <= 5: l['rates'][owner] = rat                   # one vote each, the last one counts
        if owner not in l['seen']:
            l['seen'].append(owner); k = l['uid'] + '/' + l['gn']; s.d['coins'][k] = s.d['coins'].get(k, 0) + COINS_PER_PLAYER
        s._save()

    def _get_coins(s, el, out, owner, name, picture):
        k = '%s/%s' % (owner, el.get('gn', '')); c = s.d['coins'].pop(k, 0) if owner else 0
        if c: s._save()
        out.set('c', str(c))

    def _get_sh_levels(s, el, out, owner, name, picture):
        for l in s._of(el.get('gn', '')):
            if owner and l['uid'] == owner: out.append(s._node(l))

    def _get_top(s, el, out, owner, name, picture):
        """t = b(est), l(atest), r(andom); c = how many"""
        a = s._of(el.get('gn', '')); t = el.get('t')
        if t == 'r': random.shuffle(a)
        elif t == 'l': a.sort(key=lambda l: (-l['updated'], -int(l['id'])))
        else: a.sort(key=lambda l: (-s.rating(l), -len(l['rates']), -l['v'], int(l['id'])))
        for i, l in enumerate(a[:max(0, min(100, int(el.get('c') or 100)))]): out.append(s._node(l, i + 1))

    def _search(s, el, out, owner, name, picture):
        """t = k(eyword: name or author), a(uthor), g(ame name)"""
        w = el.get('w', '').strip().lower(); t = el.get('t'); size = max(1, min(100, int(el.get('ps') or 100))); page = max(1, int(el.get('pn') or 1))
        hit = [l for l in s._of(el.get('gn', '')) if w and ((t != 'a' and w in l['n'].lower()) or (t != 'g' and w in l['un'].lower()))]
        if not hit: return NOT_FOUND
        hit.sort(key=lambda l: (-s.rating(l), -l['v'], int(l['id'])))
        for i, l in enumerate(hit[(page - 1) * size:page * size]): out.append(s._node(l, (page - 1) * size + i + 1))

    def _load_tn(s, el, out, owner, name, picture): return OK
