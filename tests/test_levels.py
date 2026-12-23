"""The games made by the players: levels.py, and the same thing through the network.   py tests/test_levels.py"""
import base64, os, shutil, sys, tempfile, time
import xml.etree.ElementTree as ET
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import levels, mpnet, mpserver

bad = []
def check(name, ok): print(('  ok    ' if ok else '  FAILED ') + name); (ok or bad.append(name))
JPG = b'\xff\xd8\xff\xe0' + b'x' * 50
D = '<level_data><scene><width>800</width><object id="a">%s</object></scene></level_data>'
tmp = tempfile.mkdtemp()
try:
    L = levels.Levels(os.path.join(tmp, 'levels'), log=lambda *a: None)
    def q(tag, who='', body='', pic=None, srv=L, **a): return srv.handle(ET.fromstring('<%s %s>%s</%s>' % (tag, ' '.join('%s="%s"' % kv for kv in a.items()), body, tag)), who, who and who.title(), pic)
    def save(who, n, id='0', gn='RECYCLE', body=D % 1, **k): return q('save_level', who, body, JPG, id=id, gn=gn, n=n, uid='someone', **k)
    ids = lambda e: [x.get('n') for x in e]
    r = save('ann', 'Jump1'); check('a game is shared', (r.get('r'), r.get('id'), r.get('ver'), r.get('lcnt')) == ('0', '1', '1', '1'))
    check('not logged in: refused', save('', 'X').get('r') == '1')
    check('name already used', q('add_level', 'bob', gn='RECYCLE', n='jump1').get('r') == '3' and save('bob', 'JUMP1').get('r') == '3')
    check('the same name in the other game maker', save('bob', 'Jump1', gn='BOMBER').get('r') == '0')
    r = save('ann', 'Jump1', id='1', body=D % 2); check('changed: new version, same number', (r.get('id'), r.get('ver')) == ('1', '2'))
    check('somebody else cannot change it', save('bob', 'Hack', id='1').get('r') == '4')
    check('somebody else cannot delete it', q('del_level', 'bob', id='1').get('r') == '1' and '1' in L.d['levels'])
    r = q('get_level', 'bob', id='1'); check('the game comes back as it was sent', ET.tostring(r[0], encoding='unicode') == D % 2)
    check('unknown game', q('get_level', 'bob', id='99').get('r') == '4' and q('get_level', 'bob', id='../1').get('r') == '4')
    for n in ('a b', '../x', '', 'x' * 21, 'a/b', 'é'): check('refused name %r' % n, save('ann', n).get('r') == '2')
    check('empty or huge game refused', save('ann', 'E', body='<level_data/>').get('r') == '6' and save('ann', 'E', body='<level_data>' + '<a/>' * 6000 + '</level_data>').get('r') == '6')
    q('end_level', 'bob', id='1', rat='4', end='1'); q('end_level', 'bob', id='1', rat='5', end='1'); q('end_level', 'cat', id='1', rat='0', end='0'); q('end_level', 'ann', id='1', rat='5', end='1')
    i = q('get_level_info', 'bob', id='1')[0]; check('plays and stars: one vote each, not one\'s own', (i.get('v'), i.get('r'), i.get('un')) == ('3', '5', 'Ann'))
    check('coins: once for each new player, paid once', [q('get_coins', 'ann', gn='RECYCLE').get('c') for _ in '12'] == ['20', '0'])
    save('cat', 'Low'); q('end_level', 'bob', id='3', rat='2', end='1'); save('cat', 'New')
    check('best games', ids(q('get_top', gn='RECYCLE', t='b', c='100')) == ['Jump1', 'Low', 'New'] and [x.get('pos') for x in q('get_top', gn='RECYCLE', t='b', c='2')] == ['1', '2'])
    check('latest games', ids(q('get_top', gn='RECYCLE', t='l', c='1')) == ['New'])
    check('random games', sorted(ids(q('get_top', gn='RECYCLE', t='r', c='12'))) == ['Jump1', 'Low', 'New'])
    s = lambda t, w: ids(q('search', gn='RECYCLE', t=t, w=w, ps='100', pn='1'))
    check('search: word, author, name', (s('k', 'ju'), s('a', 'CAT'), s('g', 'cat'), s('g', 'lo')) == (['Jump1'], ['Low', 'New'], [], ['Low']))
    check('one\'s own games', ids(q('get_sh_levels', 'cat', gn='RECYCLE')) == ['Low', 'New'])
    for k in range(9): save('dan', 'D%d' % k)
    check('ten games at most', save('dan', 'D9').get('r') == '0' and save('dan', 'D10').get('r') == '7')
    check('delete', q('del_level', 'dan', id=q('get_sh_levels', 'dan', gn='RECYCLE')[0].get('id')).get('r') == '0' and len(q('get_sh_levels', 'dan', gn='RECYCLE')) == 9)
    M = levels.Levels(L.dir); check('still there after a restart', len(M.d['levels']) == len(L.d['levels']) and M.picture('1') == JPG and M.d['next'] == L.d['next'])
    open(os.path.join(L.dir, 'index.json'), 'w').write('{broken'); M = levels.Levels(L.dir, log=lambda *a: None)
    check('unreadable index: numbers are not used again', M.d['next'] >= 13 and os.path.exists(os.path.join(L.dir, 'index.broken.json')))

    # ---- through the network
    hub = mpserver.Hub(os.path.join(tmp, 'mp'), log=lambda *a: None); cfg = mpnet.ServerConfig(os.path.join(tmp, 'server.json')); cfg['port'] = 0; cfg['lan_discovery'] = False
    try: net = mpnet.NetServer(hub, cfg, log=lambda *a: None, bind='127.0.0.1').start()
    except OSError: cfg['port'] = 17877; net = mpnet.NetServer(hub, cfg, log=lambda *a: None, bind='127.0.0.1').start()
    def login(ident, name, pw='local'):
        sk, _ = mpnet.connect('127.0.0.1', net.port, '', ident=ident); sk.sendall(('<a_lru n="%s" p="%s"/>1|0|1|#\0' % (name, pw)).encode()); sk.settimeout(5)
        check('login of ' + name, b'r="0"' in sk.recv(4096)); return sk
    def ask(ident, key, x, pic=None):
        return ET.fromstring(mpnet.level_request('127.0.0.1', net.port, '', ident, {'key': key, 'xml': x, 'pic': base64.b64encode(pic or b'').decode()})['xml'])
    check('the server says it keeps games', mpnet.connect('127.0.0.1', net.port, query=True)[1].get('levels') == 1)
    a = login('launcherA', 'Leo'); b_ = login('launcherB', 'Zed'); ka, kb = 'a' * 40, 'b' * 40
    sv = '<save_level uid="1" gn="BOMBER" id="0" n="Sky" tnurl="x">' + D % 7 + '</save_level>'
    r = ask('launcherA', ka, sv, JPG); check('shared through the network, without an account', r.get('r') == '0' and r.get('id') == '1')
    t = ask('launcherB', kb, '<get_top gn="BOMBER" t="b" c="10"/>'); check('the other player sees it', [(x.get('n'), x.get('un')) for x in t] == [('Sky', 'Leo')])
    check('its picture', base64.b64decode(mpnet.level_request('127.0.0.1', net.port, '', '', {'picture': '1'})['pic']) == JPG)
    check('the other player cannot delete it', ask('launcherB', kb, '<del_level id="1"/>').get('r') == '1')
    check('nobody logged in: read only', ask('stranger', kb, sv).get('r') == '1' and len(ask('stranger', kb, '<get_top gn="BOMBER" t="l" c="5"/>')) == 1)
    a.close(); time.sleep(.3); a = login('launcherA2', 'Leo'); check('back later: still the owner', len(ask('launcherA2', ka, '<get_sh_levels gn="BOMBER"/>')) == 1)
    b_.sendall(b'<p/>1|0|1|#\0'); check('the requests did not disturb the game connection', b'<p' in b_.recv(4096))
    for x in ('<!DOCTYPE a [<!ENTITY b "c">]><get_top/>', 'garbage', '<os/>'):
        try: ok = ask('launcherA2', ka, x).get('r') == '2'
        except mpnet.JoinError: ok = True
        check('bad request %r' % x[:12], ok)
    check('admin commands', 'Sky' in net.command('levels') and net.command('dellevel 1') == 'removed 1' and net.command('levels') == 'no shared game')
    net.stop()
finally: shutil.rmtree(tmp, ignore_errors=True)
print('ALL OK' if not bad else '%d FAILED: %s' % (len(bad), bad)); sys.exit(bool(bad))
