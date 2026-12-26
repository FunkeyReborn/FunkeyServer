"""Fair play (anti-cheat), done by the server alone.  Off by default: server.json "fair_play", the admin panel, or "fairplay on".

The game saves its whole profile on the server, and loads the server's copy when that one has a higher version ("sid").
So a save that gained too much since the last one is refused: the last good copy stays, with a version above the player's,
and his game takes it back at the next login.  A first save starts from the money of a new player.
Angus' Lab (the Trunk shop) keeps its prices: its money is earned by playing, 1 for every "fair_loot_rate" coins that the
accepted saves gain.  What is bought there is allowed in the next save.

Limit: a client that never saves on the server (FunkeyReborn keeps its save on its PC) cannot be checked.

  server.json   "fair_coins": 5000, "fair_coconuts": 200, "fair_items": 20      the most a save may add
                "fair_loot_rate": 10                                               coins earned for 1 in Angus' Lab
"""
import json, os, re, threading
import xml.etree.ElementTree as ET

START_COINS, START_NUTS = 100, 0
_lock = threading.RLock()


def cfg(hub):
    return getattr(getattr(hub, 'policy', None), 'cfg', None)


def on(hub):
    c = cfg(hub)
    return bool(c and c['fair_play'])


def with_sid(text, sid):
    """the profile with this version number"""
    head = re.search(r'<profile\b[^>]*>', text)
    if not head: return text
    tag, n = re.subn(r'\ssid="[^"]*"', ' sid="%d"' % sid, head.group(0), count=1)
    if not n: tag = tag.replace('<profile', '<profile sid="%d"' % sid, 1)
    return text[:head.start()] + tag + text[head.end():]


def _int(v):
    try: return int(float(v))
    except (TypeError, ValueError, OverflowError): return 0


def holdings(root):
    """(coins, coconuts, number of items, familiars) of a profile"""
    items = sum(max(0, _int(i.get('total'))) for i in root.findall('./menu/items/*'))
    return _int(root.get('balance')), _int(root.get('coconuts')), items, len(root.findall('./trunk/familiars/*'))


def _allow_file(folder): return os.path.join(folder, 'allow.json')


def _allowance(folder):
    try:
        with open(_allow_file(folder), encoding='utf-8') as f: a = json.load(f)
        return [int(x) for x in a][:4]
    except (OSError, ValueError, TypeError): return [0, 0, 0, 0]


def allow(folder, coins=0, nuts=0, items=0, familiars=0):
    """what the admin gave: the next save may hold that much more"""
    with _lock:
        os.makedirs(folder, exist_ok=True)
        a = [x + y for x, y in zip(_allowance(folder), (coins, nuts, items, familiars))]
        with open(_allow_file(folder), 'w', encoding='utf-8') as f: json.dump(a, f)


def _purse(folder):
    try:
        with open(os.path.join(folder, 'lab.json'), encoding='utf-8') as f: p = json.load(f)
        return {'earned': int(p['earned']), 'spent': int(p['spent'])}
    except (OSError, ValueError, TypeError, KeyError): return {'earned': 0, 'spent': 0}


def _keep_purse(folder, p):
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, 'lab.json'), 'w', encoding='utf-8') as f: json.dump(p, f)


def wallet(hub, folder):
    """what the player can spend in Angus' Lab"""
    p = _purse(folder)
    return max(0, p['earned'] // max(1, cfg(hub)['fair_loot_rate']) - p['spent'])


def spend(hub, folder, cost):
    with _lock:
        if cost > wallet(hub, folder): return False
        p = _purse(folder); p['spent'] += cost; _keep_purse(folder, p)
        return True


def check(hub, folder, old, new):
    """old: the stored profile or None, new: the one the game sends (both text).  -> (accepted, text to keep, why)"""
    c = cfg(hub)
    with _lock:
        now = holdings(ET.fromstring(new))
        if old is None:
            # nothing to compare with: the money of a new player
            over = now[0] > START_COINS + c['fair_coins'] or now[1] > START_NUTS + c['fair_coconuts'] or now[2] > c['fair_items'] or now[3] > 0
            if not over: return True, new, ''
            head = re.search(r'<profile\b[^>]*>', new)
            tag = head.group(0)
            tag = re.sub(r'\sbalance="[^"]*"', ' balance="%d"' % START_COINS, tag)
            tag = re.sub(r'\scoconuts="[^"]*"', ' coconuts="%d"' % START_NUTS, tag)
            clean = ET.fromstring(new[:head.start()] + tag + new[head.end():])
            for path in ('./menu/items', './trunk/familiars'):
                for box in clean.findall(path):
                    for child in list(box): box.remove(child)
            return False, ET.tostring(clean, encoding='unicode'), 'first save: coins %d, coconuts %d, items %d, familiars %d' % now
        before = holdings(ET.fromstring(old)); gift = _allowance(folder)
        limit = (c['fair_coins'], c['fair_coconuts'], c['fair_items'], 0)
        over = ['%s +%d' % (name, n - b) for name, n, b, m, g in zip(('coins', 'coconuts', 'items', 'familiars'), now, before, limit, gift) if n - b > m + g]
        if over: return False, old, ', '.join(over)
        earned = now[0] - before[0] - gift[0]
        if earned > 0:
            p = _purse(folder); p['earned'] += earned; _keep_purse(folder, p)
        try: os.remove(_allow_file(folder))
        except OSError: pass
        return True, new, ''
