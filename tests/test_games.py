"""Plays every multiplayer game with two simulated players against the server code (no network)."""
import os, re, sys, tempfile, time, threading
import xml.etree.ElementTree as ET
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import mpserver, mpgames
from mpgames import *

bad = []
def check(what, ok, info=''):
    print(('ok   ' if ok else 'FAIL ') + what + ('' if ok else '   ' + repr(info)[:600]))
    if not ok: bad.append(what)

class P:
    """a player: keeps every message received; route follows the room like the real client"""
    def __init__(s, hub, name):
        s.got = []; s.cv = threading.Condition(); s.pos = 0; s.bid = '0'; s.pid = '1'
        s.sess = hub.new_session(s.out)
        _, u = hub.register(name, 'pw'); s.sess.user = u
    def out(s, b):
        for m in b.decode().split('\0'):
            if not m: continue
            w = re.match(r'<h(\d+)_(\w+)>(.*)</h\1_\2>$', m)
            if w and w.group(3).startswith('<jn ') and 'r="0"' in m: s.bid = ET.fromstring(w.group(3)).get('bid')
            with s.cv: s.got.append((w.group(2), w.group(3)) if w else ('', m)); s.cv.notify_all()
    def send(s, m): s.sess.feed(('%s1|1|%s|%s#\0' % (m, s.pid, s.bid)).encode())
    def wait(me, tag, secs=6, **attrs):
        """next message with this tag (and attributes); messages before it are skipped"""
        end = time.time() + secs
        with me.cv:
            while True:
                while me.pos < len(me.got):
                    _, m = me.got[me.pos]; me.pos += 1
                    try: el = ET.fromstring(m)
                    except ET.ParseError: continue
                    if el.tag == tag and all(el.get(k) == str(v) for k, v in attrs.items()): return el
                if not me.cv.wait(max(0, end - time.time())) and time.time() >= end: return None
    def seen(s, tag): return [m for _, m in s.got if m.startswith('<' + tag)]

def table(hub, pid, how='random'):
    a, b = P(hub, 'A%s%s' % (pid, how)), P(hub, 'B%s%s' % (pid, how)); a.pid = b.pid = pid
    if how == 'random':
        a.send('<jn c="0" pr="3|40001"/>'); b.send('<jn c="0" pr="0|40002"/>')
    else:
        a.send('<jn c="1" pr="3|40001"/>'); a.wait('jn', r=0); bid = a.bid
        a.sess.feed(('<u_inv f="%s" t="%s" p="%s" bid="%s" gid="1" av="40001"/>1|1|1|0#\0' % (a.sess.user['id'], b.sess.user['id'], pid, bid)).encode())
        inv = b.wait('u_inv'); b.send('<jn c="1" bid="%s" pr="0|40002"/>' % inv.get('bid'))
    oa, ob = a.wait('oj'), b.wait('oj')
    ok = oa is not None and ob is not None and oa.get('n') == b.sess.name() and oa.get('pr') == '0|40002' and ob.get('pr') == '3|40001'
    check('%s: %s opponent' % (hub.games[pid].NAME, how), ok, (a.got, b.got))
    return a, b
def both(a, b, m): a.send(m); b.send(m)

def common(hub, pid):
    a, b = table(hub, pid, 'invited')
    go = {'5': 'nr', '8': 'rd'}.get(pid, 'sg'); both(a, b, '<rtt/>' if pid == '8' else '<rp/>'); ok = a.wait(go) is not None and b.wait(go) is not None
    a.send('<ms m="hello"/>'); x = b.wait('ms')
    ok = ok and x is not None and x.get('m') == 'hello' and x.get('n') == a.sess.name()
    hub.drop(a.sess); check('%s: start, chat, lost connection' % hub.games[pid].NAME, ok and b.wait('go', r=GONE) is not None, b.got)

def main():
    hub = mpserver.Hub(tempfile.mkdtemp(), log=lambda *a: bad.append(' '.join(map(str, a))) if 'error' in str(a) or 'timer' in str(a) else None)
    for pid in ('3', '4', '5', '6', '8', '9', '11', '12'): common(hub, pid)

    # ---- waiting room, refusals
    a, b, c = (P(hub, n) for n in ('Wait1', 'Wait2', 'Wait3'))
    for p in (a, b, c): p.pid = '9'
    a.send('<jn c="1"/>'); a.wait('jn'); b.send('<jn c="0"/>'); b.wait('jn')
    check('a room opened for a friend is not given to strangers', a.bid != b.bid)
    a.send('<lv/>'); c.send('<jn c="1" bid="%s"/>' % a.bid); check('closed room refused', c.wait('jn', r=1) is not None, c.got); b.send('<lv/>')

    # ---- Chinese checkers
    G = ChineseCheckers; G.GRACE = -19.8; g = hub.games['9']
    a, b = table(hub, '9'); both(a, b, '<rp/>'); a.wait('sg'); b.wait('sg')
    check('checkers: first turn', a.wait('nt', p=0) is not None)
    G.GRACE = 5
    x = b.wait('nt', p=1); check('checkers: a missed turn passes', x is not None, b.got)
    b.send('<mv pi="7" x="5" y="12"/>'); x = a.wait('mv'); check('checkers: move shown to both', x is not None and x.get('p') == '1' and b.wait('mv') is not None)
    both(a, b, '<rt/>'); check('checkers: then the other plays', a.wait('nt', p=0) is not None)
    r = g.room_of(a.sess); r.pieces[0] = [[x, 1] for x in range(9)] + [[4, 4]]
    a.send('<mv pi="9" x="4" y="3"/>'); both(a, b, '<rt/>')
    check('checkers: win', a.wait('go', r=WIN) is not None and b.wait('go', r=LOSE) is not None, a.got)
    both(a, b, '<pa/>'); ok = a.wait('pa') is not None; both(a, b, '<rp/>'); a.wait('sg')
    check('checkers: play again, the other one starts', ok and a.wait('nt', p=1) is not None)
    a.send('<lv/>'); check('checkers: opponent left', b.wait('go', r=LEFT) is not None)

    # ---- boxing
    a, b = table(hub, '3'); both(a, b, '<rp/>'); x = a.wait('nr'); check('boxing: round', x is not None and x.get('ph') == '200' and x.get('pl') == '3')
    a.send('<pe e="1" h="0"/>'); check('boxing: dodge relayed', b.wait('oe', e=1, h=200) is not None, b.got)
    for life in (2, 1, 0):
        for _ in range(4): a.send('<pe e="8" h="50"/>')
        ok = b.wait('pe', e=10) is not None and a.wait('oe', e=10) is not None
        if life: both(a, b, '<rp/>'); x = b.wait('nr'); ok = ok and x is not None and x.get('pl') == str(life) and x.get('ph') == '200'
        check('boxing: knock-out, %d left' % life, ok, b.got[-6:])
    check('boxing: result', a.wait('go', r=WIN) is not None and b.wait('go', r=LOSE) is not None)

    # ---- soccer
    a, b = table(hub, '5'); a.wait('cc'); b.wait('cc')
    check('soccer: roles', 'c="1"' in a.seen('cc')[0] and 'c="2"' in b.seen('cc')[0])
    k, o = a, b
    for shot in range(1, 11):
        both(a, b, '<rp/>'); ok = k.wait('nr') is not None and o.wait('nr') is not None
        k.send('<sp x="1.5" y="2" z="3" p="4"/>'); ok = ok and o.wait('sp', x='1.5') is not None
        o.send('<bs c="%d" m="1" lx="2" d="0"/>' % (2 if k is a else 1)); ok = ok and k.wait('bs', lx=2) is not None
        if not ok: check('soccer: shot %d' % shot, False, (a.got[-5:], b.got[-5:]))
        if shot == 5: ok = k.wait('cc', c=2) is not None and o.wait('cc', c=1) is not None; check('soccer: roles swapped', ok); k, o = o, k
    check('soccer: result', a.wait('go', r=WIN) is not None and b.wait('go', r=LOSE) is not None and 's="5"' in a.seen('ps')[-1], a.got[-3:])
    both(a, b, '<pa/>'); a.wait('pa'); check('soccer: play again, roles the other way round', a.wait('cc', c=2) is not None); both(a, b, '<rp/>'); check('soccer: then the first shot', a.wait('nr') is not None)

    # ---- pool
    def er(who, p, down, s=0, right=0):
        balls = ''.join('<b x="%d" y="0" i="%d" s="%d"/>' % (100 + 20 * down.index(n) if n in down else 5, n, n in down) for n in range(1, 17))
        return '<er u="%s" s="%d" so="0" st="0" p="%d">%s</er>' % (p.sess.user['id'], s, right, balls)
    a, b = table(hub, '6'); both(a, b, '<rp/>'); ua, ub = a.sess.user['id'], b.sess.user['id']
    check('pool: first turn', b.wait('nt', u=ua) is not None)
    a.send('<cs cx="1"/>'); a.send('<sp dx="1"><b x="1" y="2" j="1" s="0"/></sp>'); check('pool: shot relayed', b.wait('cs') is not None and b.wait('sp') is not None and '<b x="1"' in b.seen('sp')[-1])
    both(a, b, er(0, a, [])); check('pool: nothing in, change', b.wait('nt', u=ub) is not None)
    both(a, b, er(0, b, [12, 3])); check('pool: first ball gives the group, same player', a.wait('nt', u=ub) is not None)
    both(a, b, er(0, b, [12, 3, 4])); check('pool: only a ball of the opponent', a.wait('nt', u=ua) is not None and b.wait('os', s=1000) is not None, b.got[-6:])
    both(a, b, er(0, a, [12, 3, 4, 2, 5, 6, 7, 8])); check('pool: own balls', b.wait('nt', u=ua) is not None)
    both(a, b, er(0, a, [12, 3, 4, 2, 5, 6, 7, 8, 9], right=1)); check('pool: eight in the right pocket', a.wait('go', r=WIN) is not None and b.wait('go', r=LOSE) is not None, a.got[-4:])
    both(a, b, '<pa/>'); a.wait('pa'); both(a, b, '<rp/>'); b.wait('nt', u=ub); both(a, b, er(0, b, [9])); check('pool: eight too early loses', b.wait('go', r=LOSE) is not None)

    # ---- mahjong
    M = Mahjong; M.COUNTDOWN = 0; a, b = table(hub, '4'); s = b.wait('ts').get('s'); both(a, b, '<rp/>')
    check('mahjong: 166 tiles', len(s) == 166 * 5 and min(s) >= 'A')
    check('mahjong: turns', a.wait('pt') is not None and b.wait('ot') is not None)
    r = hub.games['4'].room_of(a.sess); r.tiles = {(1, 1, 0): (1, 5), (2, 1, 0): (2, 2), (3, 1, 0): (1, 5), (5, 1, 0): (13, 0), (7, 1, 0): (14, 0), (9, 1, 0): (12, 0), (11, 1, 0): (10, 0), (13, 1, 0): (10, 0)}
    t = lambda *xs: '<tr>%s</tr>' % ''.join('<t x="%d" y="1" z="0"/>' % x for x in xs)
    a.send(t(1, 2)); b.send(t(1, 3)); n = len(b.seen('tr')); a.send(t(1, 3)); x = b.wait('tr')
    check('mahjong: only a legal pair, only in turn', n == 0 and x is not None and len(x) == 2 and b.wait('oi', s=50) is not None)
    a.send(t(5)); check('mahjong: freeze', b.wait('fr') is not None)
    e = r.end; a.send(t(11, 13)); check('mahjong: time bonus', r.end - e > 4.9, r.end - e)
    a.send(t(7)); check('mahjong: shuffle', len(b.wait('ts').get('s')) == 10)
    a.send(t(2, 9)); check('mahjong: wand; the table is empty, points decide', a.wait('go', r=WIN) is not None, a.got[-4:])
    M.TURN = -1; both(a, b, '<pa/>'); a.wait('pa'); both(a, b, '<rp/>'); check('mahjong: out of lives', b.wait('go', secs=20, r=LOSE_IDLE) is not None and a.wait('go', r=WIN_IDLE) is not None, b.got[-5:]); M.TURN = 20

    # ---- fight
    a, b = table(hub, '8'); check('fight: sides', 'p="1"' in a.seen('jn')[0] and 'p="2"' in b.seen('jn')[0])
    both(a, b, '<rtt v="1"/>'); check('fight: round 1', b.wait('rd') is not None)
    a.send('<_ep b="1" x="3" dx="1"extP="2"/>'); check('fight: move relayed (malformed message of the game)', any('extP="2"' in m for m in b.seen('_ep')), b.got[-2:])
    b.send('<_hr v="60"/>'); b.send('<_hr v="40"/>'); check('fight: knock-out', a.wait('ro', p=1, t=0) is not None)
    both(a, b, '<rtt v="1"/>'); a.wait('rd'); b.wait('rd'); b.send('<_hr v="100"/>'); check('fight: result', a.wait('go', r=WIN) is not None and b.wait('go', r=LOSE) is not None)
    both(a, b, '<rtt v="1"/>'); both(a, b, '<pa/>'); check('fight: play again', a.wait('rd') is not None)

    # ---- Rasteroids
    a, b = table(hub, '11'); both(a, b, '<rp/>'); check('rasteroids: level', a.wait('nr', c=1) is not None and b.wait('nr', c=0) is not None)
    check('rasteroids: turn', a.wait('tc', t=1) is not None and b.wait('tc', t=0) is not None)
    b.send('<mv wid="1" dir="37" ac="0"/>'); a.send('<fs uid="1" wid="1" an="45" pw="3" arm="1"/>'); check('rasteroids: shot', b.wait('fs', an=45) is not None and not a.seen('mv'))
    both(a, b, '<dc/>'); check('rasteroids: next turn', b.wait('tc', t=1) is not None)
    b.send('<ro go="1" rn="0" gor="0"/>'); check('rasteroids: next level', a.wait('nr') is not None and b.wait('nr') is not None); b.wait('tc', t=1)
    b.send('<ro go="0" rn="1" gor="0"/>'); check('rasteroids: result for the other one', a.wait('go', r=0) is not None and not b.seen('go'), (a.got[-3:], b.got[-2:]))

    # ---- Lillytadd: two players, then FunkeyBot
    def lillytadd(a, b, ids):
        r = hub.games['12'].room_of(a.sess); G = hub.games['12']
        for _ in range(1500):
            if r.state != 'playing' or r.round == 3 and r.between: break
            time.sleep(0.02)
            with r.lock:
                if r.state != 'playing' or r.moved or r.between or 'turn' not in r.timers or r.first is None: 
                    if r.between:
                        for p in (a, b):
                            if p: p.send('<rp/>')
                    if r.state == 'playing' and r.moved and not b: a.send('<rt/>')
                    continue
                p = (a, b)[r.turn]
                if not p or not r.hands[r.turn] or not G.playable(r.hands[r.turn], r.ends): continue
                n = G.playable(r.hands[r.turn], r.ends)[0]; side = 1 if r.ends and r.ends[0] in BONES[n] else 0
            if len(p.seen('nt')) == 0: continue
            p.send('<mv b="%d" s="%d"/>' % (n, side))
            for x in (a, b):
                if x: x.send('<rt/>')
        return r
    a, b = table(hub, '12'); both(a, b, '<rp/>'); x = a.wait('sd'); check('lillytadd: 7 tiles', len(x.get('b').split(',')) == 7)
    r = lillytadd(a, b, None); check('lillytadd: three rounds, then the result', a.wait('go', secs=8) is not None and len(a.seen('ed')) == 3 == len(b.seen('ed')), (r.round, a.got[-5:]))
    random.uniform = lambda a, b: 0.02
    a = P(hub, 'Solo'); a.pid = '12'; a.send('<jn c="1" pr="0|1"/>'); a.wait('jn')
    a.sess.feed(('<u_inv f="%s" t="1000" p="12" bid="%s" gid="46" av="1"/>1|1|1|0#\0' % (a.sess.user['id'], a.bid)).encode())
    check('bot accepts Lillytadd', a.wait('oj', n='FunkeyBot') is not None, a.got); a.send('<rp/>')
    r = lillytadd(a, None, None); check('lillytadd with the bot', a.wait('go', secs=8) is not None and len(a.seen('ed')) == 3, (r.round, r.state, a.got[-5:]))
    n = a.pos; a.send('<pa/>'); check('bot plays again', a.wait('pa') is not None)
    a.sess.feed(('<u_inv f="%s" t="1000" p="9" bid="9" gid="45" av="1"/>1|1|1|0#\0' % a.sess.user['id']).encode()); check('bot declines the other games', a.wait('u_inr', a=4, f=a.sess.user['id'], t='1000') is not None)
    b = P(hub, 'Friend'); b.pid = a.pid = '1'
    a.send('<u_inv f="%s" t="%s" p="9" bid="9" gid="45" av="1"/>' % (a.sess.user['id'], b.sess.user['id'])); x = b.wait('u_inv')
    b.send('<u_inr f="%s" t="%s" a="3" p="9" bid="9" gid="45"/>' % (x.get('f'), b.sess.user['id']))
    check('a friend declines', a.wait('u_inr', a=3, t=b.sess.user['id']) is not None and not b.seen('u_inr'))

    # ---- players without an account on a shared server
    def player(name, ident):
        p = P.__new__(P); p.got = []; p.cv = threading.Condition(); p.pos = 0; p.bid = '0'; p.pid = '1'; p.sess = hub.new_session(p.out); p.sess.ident = ident
        p.send('<a_lru n="%s" p="local"/>' % name); return p
    a, b, c = player('L\u00e9o', 'pc1'), player('L\u00e9o', 'pc2'), player('Friend', 'pc3')
    check('guests keep their profile name', a.wait('a_lru', r=0, n='L\u00e9o') is not None and b.wait('a_lru', r=0, n='L\u00e9o2') is not None, (a.got, b.got))
    check('the name of an account is not given away', c.wait('a_lru', r=0) is None, c.got)
    a.send('<u_abd n="L\u00e9o2"/>'); check('guests can be friends', a.wait('u_abd', r=0, o=1) is not None and b.wait('u_abd', r=0, o=1, n='L\u00e9o') is not None)
    b.send('<u_gbl/>'); b.wait('u_gbl'); check('friend list of a guest', 'n="L\u00e9o"' in b.got[-1][1] or 'n="L\u00e9o"' in b.got[-2][1], b.got)
    d = player('L\u00e9o', 'pc1'); check('the same player logs in again', d.wait('a_lru', r=0, n='L\u00e9o') is not None and a.sess.dead and b.wait('u_cos', o=0) is not None)

    e = player('L\u00e9o', 'pc2'); check('a numbered guest keeps his number', e.wait('a_lru', r=0, n='L\u00e9o2') is not None, e.got)

    # ---- accounts
    a = P(hub, 'Account'); a.pid = '1'
    a.send('<u_acp l="Account" o="bad" p="new"/>'); a.send('<u_acp l="Account" o="pw" p="new"/>')
    check('change of password', a.wait('u_acp', r=1) is not None and a.wait('u_acp', r=0) is not None and mpserver.check_pw(a.sess.user['pw'], 'new'))
    a.send('<u_sup fn="Leo" sq="pet?" zz="1"/>'); a.wait('u_sup', r=0); a.send('<u_gup/>'); a.send('<u_gsq l="Account"/>')
    check('profile, question', a.wait('u_gup', fn='Leo') is not None and a.wait('u_gsq', sq='pet?') is not None, a.got)

    print('ALL OK' if not bad else 'FAILED: %s' % bad); sys.stdout.flush()
    os._exit(1 if bad else 0)

if __name__ == '__main__': main()
