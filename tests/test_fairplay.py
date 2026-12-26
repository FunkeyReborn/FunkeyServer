"""Fair play (fairplay.py): saves that gain too much are refused, on the server alone.   py tests/test_fairplay.py"""
import os, re, shutil, sys, tempfile, types

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import fairplay, mpnet, mpserver

fails = []
def check(name, ok):
    print('  ok  ' if ok else '  FAIL', name)
    if not ok: fails.append(name)

def profile(coins, items=0, sid=1):
    box = ''.join('<item id="%da" total="1" used="0"/>' % i for i in range(items))
    return '<profile sid="%d" coconuts="0" balance="%d" name="Leo"><menu><items>%s</items></menu></profile>' % (sid, coins, box)

tmp = tempfile.mkdtemp()
try:
    cfg = dict(mpnet.DEFAULTS)
    hub = types.SimpleNamespace(policy=types.SimpleNamespace(cfg=cfg))
    check('off by default', not fairplay.on(hub))
    cfg['fair_play'] = True
    ok, keep, why = fairplay.check(hub, tmp, None, profile(100))
    check('a new player is accepted', ok)
    ok, keep, why = fairplay.check(hub, tmp, None, profile(999999, 300))
    check('a rich first save starts from zero', not ok and 'balance="100"' in keep and '<item ' not in keep)
    old = profile(1000)
    check('a normal gain is accepted', fairplay.check(hub, tmp, old, profile(3000, 5, 2))[0])
    ok, keep, why = fairplay.check(hub, tmp, old, profile(999999, 0, 2))
    check('money from nowhere is refused', not ok and keep == old and 'coins' in why)
    check('unlocking every item is refused', not fairplay.check(hub, tmp, old, profile(1000, 400, 2))[0])
    fairplay.allow(tmp, coins=50000)
    check('a gift of the admin is accepted', fairplay.check(hub, tmp, old, profile(51000, 0, 2))[0])
    check('once', not fairplay.check(hub, tmp, old, profile(51000, 0, 2))[0])
    check('version added', 'sid="7"' in fairplay.with_sid('<profile name="a">', 7))
    check('version replaced', fairplay.with_sid('<profile sid="undefined" name="a">', 7) == '<profile sid="7" name="a">')

    # Angus' Lab: paid with what was earned
    import trunk, xml.etree.ElementTree as ET
    hub.dir = tmp; hub.log = lambda *a: None
    folder = os.path.join(tmp, 'profiles', 'max')
    who = types.SimpleNamespace(user={'name': 'Max'}, guest=False, name=lambda: 'Max')
    lab = trunk.Trunk(hub)
    check('nothing earned, nothing to spend', lab.loot(who) == 0 and lab.t_bi(who, ET.Element('bi', id='0')).startswith('<glb'))
    fairplay.check(hub, folder, profile(100), profile(1600))
    check('1500 coins earned are 150 in the lab', lab.loot(who) == 150)
    check('an item is bought', lab.t_bi(who, ET.Element('bi', id='0')).startswith('<bi ') and lab.loot(who) == 50)
    check('not enough for another', lab.t_bi(who, ET.Element('bi', id='0')).startswith('<glb'))
    check('a jammer costs 10', lab.t_bj(who, ET.Element('bj', id='0')).startswith('<bj ') and lab.loot(who) == 40)
    check('the bought item is allowed in the next save', fairplay._allowance(folder)[2] == 1)

    # the whole path: a save sent in parts to a session
    out, logs = [], []
    hub.dir = tmp; hub.log = lambda *a: logs.append(a)
    s = mpserver.Session.__new__(mpserver.Session)
    s.hub = hub; s.user = {'name': 'Leo'}; s.guest = False; s.send = out.append
    def save(text):
        s.save_state = {'left': 1, 'data': ''}
        s.cmd_spp(types.SimpleNamespace(attrib={'v': text.replace('<', '&lt;').replace('>', '&gt;').replace('"', '&quot;'), 'n': '1'}), [])
        return int(re.search(r'sid="(\d+)"', open(os.path.join(tmp, 'profiles', 'leo', 'profile'), encoding='utf-8').read()).group(1))
    check('first save kept', save(profile(100, 0, 0)) == 1)
    v = save(profile(999999, 0, 1))
    stored = open(os.path.join(tmp, 'profiles', 'leo', 'profile'), encoding='utf-8').read()
    check('cheated save not stored', 'balance="100"' in stored)
    check('the server copy is newer than the one of the player', v == 3 and 'v="2"' in out[-1])
    check('the admin is told', any('fair play' in str(a[0]) for a in logs))
finally:
    shutil.rmtree(tmp, ignore_errors=True)
print('ALL OK' if not fails else '%d FAILED' % len(fails)); sys.exit(1 if fails else 0)
