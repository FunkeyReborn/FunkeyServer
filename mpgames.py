"""The two-player games of U.B. Funkeys, server side.

MPGame is the part every game shares: rooms, invitations, random opponents, "ready", play again, chat bubbles,
leaving and lost connections.  One class per game then holds its rules.  The messages were read from the code of the
games themselves; bluisblu's XmlMessageDoc helped to confirm several of them.

What a game says to a player always goes through Room.to(), which wraps it in <h{plugin}_{room}>...</h..>.
Everything that touches a room runs under room.lock, timers included.
"""
import itertools, random, re, threading, time
import xml.etree.ElementTree as ET
from xml.sax.saxutils import quoteattr

WIN, LOSE, DRAW = 0, 1, 2                 # result codes of <go r=""/>, seen from the player who gets it
GONE, LEFT = 4, 5                         # the opponent lost the connection / left: counts as a win
WIN_IDLE, LOSE_IDLE = 7, 9                # the opponent / the player missed too many turns

ROOM_IDS = itertools.count(100)

def xml(tag, body='', **attrs):
    head = '<%s%s' % (tag, ''.join(' %s=%s' % (k, quoteattr(str(v))) for k, v in attrs.items()))
    return head + ('>%s</%s>' % (body, tag) if body else '/>')

def num(el, name, default=0):
    try: return int(float(el.get(name, default)))
    except (TypeError, ValueError, OverflowError): return default

class Room:
    """a table: one or two players and the state of the game in progress"""
    def __init__(s, game, owner, pr, private):
        s.game = game; s.id = str(next(ROOM_IDS)); s.lock = threading.RLock()
        s.players = [owner]; s.pr = [pr]; s.private = private
        s.state = 'waiting'               # waiting (for an opponent) -> loading -> playing -> over
        s.flags = {}                      # name -> set of the players who said it (ready, play again, ...)
        s.timers = {}; s.closed = False
        s.start_no = 0                    # which game of this room: the one who starts alternates

    # ---- talking to the players (i: 0 = who opened the room, 1 = who joined)
    def to(s, i, *msgs):
        if i < len(s.players) and s.players[i]:
            t = 'h%s_%s' % (s.game.PID, s.id)
            for m in msgs: s.players[i].send('<%s>%s</%s>' % (t, m, t))
    def all(s, *msgs):
        for i in (0, 1): s.to(i, *msgs)
    def index(s, sess): return s.players.index(sess)

    # ---- both players have to say something before the game goes on
    def said(s, name, i):
        """player i said `name`; True (once) when both have"""
        f = s.flags.setdefault(name, set()); f.add(i)
        if len(f) < 2: return False
        s.flags.pop(name); return True

    # ---- timers: one per name, a new one replaces the old one
    def after(s, name, seconds, fn, *args):
        s.cancel(name)
        def run():
            with s.lock:
                if s.closed or s.timers.get(name) is not t: return
                s.timers.pop(name)
                try: fn(*args)
                except Exception as e: s.game.hub.log('mp: %s timer' % s.game.NAME, repr(e))
        t = threading.Timer(seconds, run); t.daemon = True
        s.timers[name] = t; t.start()
    def cancel(s, *names):
        for n in names or list(s.timers):
            t = s.timers.pop(n, None)
            if t: t.cancel()

class MPGame:
    PID = ''; NAME = ''; TAGS = ()
    START_DELAY = 0
    COMMON = ('jn', 'rp', 'pa', 'lv', 'ms', 'fp', 'dw', 'dr', 'rs')
    def __init__(s, hub):
        s.hub = hub; s.rooms = {}; s.lock = threading.RLock()

    # ------------------------------------------------------------ called by the session
    def handles(s, sess, tag, parts):
        return len(parts) > 2 and parts[2] == s.PID and (tag in s.COMMON or tag in s.TAGS)

    def on_message(s, sess, el, parts, raw):
        if el.tag == 'jn': return s.join(sess, el, parts)
        r = s.room_of(sess)
        if not r: return
        with r.lock:
            if r.closed or sess not in r.players: return
            i = r.index(sess); t = el.tag
            if t == 'lv': return s.leave(r, sess, LEFT)
            if t == 'ms': return r.all(xml('ms', n=sess.name(), m=el.get('m', '')[:200]))
            if t == 'fp': return r.to(i, xml('fp', p='games/'))
            if t == 'pa': return s.play_again(r, i)
            if len(r.players) < 2: return
            if t == 'rp':
                if r.state == 'loading':
                    if r.said('ready', i): s.begin(r)
                elif r.state == 'playing': s.ready(r, i)
                return
            if r.state != 'playing': return s.outside(r, i, el, raw)
            if t == 'rs': return s.finish(r, 1 - i)
            if t in ('dw', 'dr'): return r.to(1 - i, raw)
            s.play(r, i, el, raw)

    def session_closed(s, sess):
        r = s.room_of(sess)
        if r:
            with r.lock: s.leave(r, sess, GONE)

    # ------------------------------------------------------------ rooms
    def room_of(s, sess):
        with s.lock:
            for r in s.rooms.values():
                if sess in r.players: return r

    def join(s, sess, el, parts):
        """no bid, c=0: random opponent.  no bid, c=1: opens a room, the invitation follows (u_inv).  bid: answers one."""
        pid = parts[2]; route = parts[3] if len(parts) > 3 and parts[3] else '0'
        def answer(inner): sess.send('<h%s_%s>%s</h%s_%s>' % (pid, route, inner, pid, route))
        old = s.room_of(sess); bid = el.get('bid', ''); pr = el.get('pr', '')
        if old:
            with old.lock: s.leave(old, sess, LEFT)
        with s.lock:
            if bid and bid != '0':
                r = s.rooms.get(bid)
                if not r or r.closed or len(r.players) != 1: return answer(xml('jn', r='1', bid=bid))
            else:
                r = None
                if el.get('c', '0') in ('', '0'):
                    r = next((x for x in s.rooms.values() if not x.private and not x.closed and len(x.players) == 1), None)
            if r: r.players.append(sess); r.pr.append(pr)
            else:
                r = Room(s, sess, pr, el.get('c', '0') not in ('', '0')); s.rooms[r.id] = r
        with r.lock:
            if r.closed: return answer(xml('jn', r='1', bid=r.id))       # the other one left at this very moment
            i = r.index(sess)
            answer(xml('jn', r='0', bid=r.id, **s.join_info(i)))
            if len(r.players) == 2: s.meet(r)

    def meet(s, r):
        """both players are there: each client opens the game screen, then says "rp" once the game is loaded"""
        r.state = 'loading'
        for i in (0, 1): r.to(i, xml('oj', n=r.players[1 - i].name(), pr=r.pr[1 - i]))

    def leave(s, r, sess, why):
        if sess not in r.players or r.closed: return
        i = r.index(sess); playing = r.state == 'playing'; two = len(r.players) == 2
        r.closed = True; r.cancel()
        with s.lock: s.rooms.pop(r.id, None)
        if two: r.to(1 - i, xml('go', r=why, a='0', s='0') if playing else xml('lv', r='1' if why == LEFT else '0'))

    def play_again(s, r, i):
        if r.state != 'over' or len(r.players) < 2: return
        if r.said('again', i):
            r.flags.clear(); r.state = 'loading'
            r.all(xml('pa'))
            s.again(r)

    # ------------------------------------------------------------ course of a game
    def begin(s, r):
        r.state = 'playing'; r.flags.clear(); r.first = r.start_no % 2; r.start_no += 1
        s.start(r)

    def finish(s, r, winner, idle=False):
        """winner: 0, 1 or None (draw)"""
        if r.state != 'playing': return
        r.state = 'over'; r.cancel(); r.flags.clear()
        for i in (0, 1):
            if winner is None: code = DRAW
            elif idle: code = WIN_IDLE if i == winner else LOSE_IDLE
            else: code = WIN if i == winner else LOSE
            s.send_result(r, i, code)

    def send_result(s, r, i, code): r.to(i, xml('go', r=code, a='1', s='0'))

    # ------------------------------------------------------------ what each game defines
    def join_info(s, i): return {}
    def start(s, r): pass
    def ready(s, r, i): pass                    # "rp" while playing: the client is ready for the next round
    def play(s, r, i, el, raw): pass
    def outside(s, r, i, el, raw): pass         # a message of the game while no game is running
    def again(s, r): pass

# ================================================================ Chinese checkers
class ChineseCheckers(MPGame):
    PID = '9'; NAME = 'Sushi Showdown'; TAGS = ('mv', 'rt')
    TURN = 20; GRACE = 3; MISSES = 3
    # start of a player's ten pieces, in his own point of view; he has won once all are in the last four rows
    HOME = ((4, 16), (4, 15), (5, 15), (4, 14), (5, 14), (6, 14), (4, 13), (5, 13), (6, 13), (7, 13))

    def join_info(s, i): return {'plyrs': 2, 'pi': i}

    def start(s, r):
        r.pieces = [[list(p) for p in s.HOME] for _ in (0, 1)]; r.misses = [0, 0]; r.moved = True
        r.all(xml('sg', t=s.TURN * 1000))
        r.turn = r.first
        r.after('turn', 3.5, s.give_turn, r)

    def give_turn(s, r):
        r.moved = False; r.flags.pop('rt', None)
        r.all(xml('nt', p=r.turn))
        r.after('turn', s.TURN + s.GRACE, s.missed, r)

    def missed(s, r):
        r.misses[r.turn] += 1
        if r.misses[r.turn] >= s.MISSES: return s.finish(r, 1 - r.turn, idle=True)
        r.turn = 1 - r.turn; s.give_turn(r)

    def play(s, r, i, el, raw):
        if el.tag == 'mv':
            pi, x, y = num(el, 'pi', -1), num(el, 'x', -1), num(el, 'y', -1)
            if i != r.turn or r.moved or not 0 <= pi < 10 or not (0 <= x <= 16 and 0 <= y <= 16): return
            r.moved = True; r.misses[i] = 0; r.pieces[i][pi] = [x, y]
            r.all(xml('mv', p=i, pi=pi, x=x, y=y))
            r.after('turn', 6, s.next, r)           # in case a client never says that the move is shown
        elif el.tag == 'rt' and r.moved and r.said('rt', i): s.next(r)

    def next(s, r):
        if all(p[1] <= 3 for p in r.pieces[r.turn]): return s.finish(r, r.turn)
        r.turn = 1 - r.turn; s.give_turn(r)

# ================================================================ Boxing
class Boxing(MPGame):
    PID = '3'; NAME = "Rock 'Em Sock 'Em Sprocket"; TAGS = ('pe',)
    HP = 200; LIVES = 3; KNOCKED_OUT = 10
    BLOWS = (3, 4, 5, 6, 7, 8)

    def start(s, r):
        r.lives = [s.LIVES, s.LIVES]; r.score = [0, 0]
        r.all(xml('pr', p='', k=300, d=500, z=3000))
        s.new_round(r); r.all(xml('sg', t='0'))
        # In the game a robot can only be hit once it has come back to rest after a movement: make both dodge once.
        r.after('warm-up', 2, lambda: [r.to(i, xml('oe', e=1, h=r.hp[i])) for i in (0, 1)])

    def new_round(s, r):
        r.hp = [s.HP, s.HP]; r.down = False
        for i in (0, 1): r.to(i, xml('nr', pl=r.lives[i], ol=r.lives[1 - i], ph=r.hp[i], oh=r.hp[1 - i]))

    def ready(s, r, i):
        if r.down and r.said('round', i): s.new_round(r)

    def play(s, r, i, el, raw):
        e = num(el, 'e'); o = 1 - i
        if r.down or not 0 <= e < s.KNOCKED_OUT + 3 or e == s.KNOCKED_OUT: return
        hit = max(0, min(num(el, 'h'), 100)) if e in s.BLOWS else 0
        r.hp[o] = max(0, r.hp[o] - hit)
        if hit: r.score[i] += hit * 10
        r.to(o, xml('oe', e=e, h=r.hp[o]))           # h: what the player who is hit has left
        if r.hp[o]: return
        r.cancel('warm-up'); r.down = True; r.lives[o] -= 1; r.score[i] += 500
        r.to(o, xml('pe', e=s.KNOCKED_OUT)); r.to(i, xml('oe', e=s.KNOCKED_OUT, h=0))
        for k in (0, 1): r.to(k, xml('ps', s=r.score[k]), xml('os', s=r.score[1 - k]))
        if not r.lives[o]: s.finish(r, i)

# ================================================================ Soccer (penalty shoot-out)
class Soccer(MPGame):
    PID = '5'; NAME = 'Rainbow Shootout'; TAGS = ('cm', 'sp', 'bs')
    KICKER, KEEPER = 1, 2
    SHOTS = 5                              # per player
    IDLE = 60

    def meet(s, r):
        MPGame.meet(s, r); s.again(r)

    def again(s, r):
        """The roles come before anything else: each game shows them, then says "rp".  No "sg" here, it would show them again."""
        r.role = [s.KICKER, s.KEEPER] if r.start_no % 2 == 0 else [s.KEEPER, s.KICKER]; s.roles(r)

    def start(s, r):
        r.shots = 0; r.score = [0, 0]; s.new_shot(r)

    def new_shot(s, r):
        r.shooting = True; r.all(xml('nr'))
        r.after('idle', s.IDLE, s.idle, r)

    def roles(s, r):
        for i in (0, 1): r.to(i, xml('cc', c=r.role[i]))

    def ready(s, r, i):
        if not r.shooting and r.said('round', i): s.new_shot(r)

    def idle(s, r): s.finish(r, r.role.index(s.KEEPER), idle=True)       # the kicker never shot

    def play(s, r, i, el, raw):
        t = el.tag
        if t == 'cm': r.to(1 - i, xml('cm', d=el.get('d', ''), x=el.get('x', '')))
        elif t == 'sp' and r.shooting and r.role[i] == s.KICKER:
            r.to(1 - i, xml('sp', x=el.get('x', ''), y=el.get('y', ''), z=el.get('z', ''), p=el.get('p', '')))
        elif t == 'bs' and r.shooting and r.role[i] == s.KEEPER:         # the keeper's game knows how the shot ended
            r.shooting = False; r.cancel('idle')
            k = 1 - i; r.shots += 1
            r.to(k, xml('bs', c=el.get('c', ''), m=el.get('m', ''), lx=el.get('lx', ''), d=el.get('d', '')))
            if num(el, 'c') == 2: r.score[k] += 1
            for n in (0, 1): r.to(n, xml('ps', s=r.score[n]), xml('os', s=r.score[1 - n]))
            if r.shots == s.SHOTS: r.role.reverse(); s.roles(r)
            elif r.shots >= 2 * s.SHOTS:
                a, b = r.score; s.finish(r, None if a == b else int(b > a))

# ================================================================ Pool (8-ball)
class Pool(MPGame):
    PID = '6'; NAME = 'Bombastic Billiards'; TAGS = ('cs', 'sp', 'er', 'pc', 'ba')
    TURN = 60; MISSES = 2; EIGHT = 9; CUE = 1
    # The balls are simulated by both clients from the same shot; the one who played reports the result.

    def start(s, r):
        r.misses = [0, 0]; r.group = None; r.brk = True; r.down = set(); r.score = [0, 0]; r.report = None
        r.all(xml('sg', t=s.TURN * 1000))
        r.turn = r.first
        r.after('turn', 1.5, s.give_turn, r)

    def give_turn(s, r):
        r.report = None; r.flags.pop('end', None)
        r.all(xml('nt', u=r.players[r.turn].user['id']))
        r.after('turn', s.TURN + 4, s.too_late, r)

    def too_late(s, r):
        r.misses[r.turn] += 1
        if r.misses[r.turn] >= s.MISSES: return s.finish(r, 1 - r.turn, idle=True)
        r.turn = 1 - r.turn; s.scores(r); s.give_turn(r)         # the clients add points of their own when the time is up: put them right

    @staticmethod
    def kind(b): return 0 if 2 <= b <= 8 else 1 if 10 <= b <= 16 else None

    def play(s, r, i, el, raw):
        t = el.tag
        if t == 'er':
            if i == r.turn and r.report is None: r.report = el
            if r.said('end', i): s.judge(r)
            elif i == r.turn: r.after('turn', 10, s.judge, r)            # the other client may be late or stuck
        elif i == r.turn:
            if t == 'sp': r.misses[i] = 0; r.after('turn', 45, s.too_late, r)        # the balls are rolling
            r.to(1 - i, raw)

    def judge(s, r):
        el = r.report
        if el is None: return s.give_turn(r)
        r.report = None; r.cancel('turn'); r.flags.pop('end', None)
        me = r.turn; foul = num(el, 's')
        balls = {num(b, 'i'): b for b in el.findall('b')}
        new = sorted((b for b, e in balls.items() if e.get('s') == '1' and b != s.CUE and b not in r.down),
                     key=lambda b: num(balls[b], 'x'))                   # pocketed balls are lined up in the order they fell
        mine = {b for b in r.down if r.group and s.kind(b) == r.group[me]}
        r.down.update(new)
        if s.EIGHT in new:
            won = len(mine) == 7 and num(el, 'p') == 1 and not foul
            w = me if won else 1 - me
            r.score[w] += 1500 if won else 1000; s.scores(r)
            return s.finish(r, w)
        if r.brk: r.brk = False; again = bool(new) and not foul
        elif r.group is None:
            again = bool(new) and not foul
            if new: k = s.kind(new[0]); r.group = [k, 1 - k] if me == 0 else [1 - k, k]
        else: again = not foul and any(s.kind(b) == r.group[me] for b in new)
        s.scores(r)
        if not again: r.turn = 1 - me
        r.after('turn', 1, s.give_turn, r)

    def scores(s, r):
        pts = [r.score[i] + (500 * sum(s.kind(b) == r.group[i] for b in r.down) if r.group else 0) for i in (0, 1)]
        for i in (0, 1): r.to(i, xml('ps', s=pts[i]), xml('os', s=pts[1 - i]))

# ================================================================ Mahjong
class Mahjong(MPGame):
    PID = '4'; NAME = 'Jongg Challenge'; TAGS = ('tr',)
    TURN = 20; LIVES = 3; COUNTDOWN = 3
    # suits: numbers, circles, bamboos, winds, dragons, flowers, seasons, +200, +400, +25% time, +75% time, wand, freeze, shuffle
    COST = {1: 50, 2: 100, 3: 150, 4: 200, 5: 250, 6: 300, 7: 350, 8: 200, 9: 400}
    TIME = {10: .25, 11: .75}
    WAND, FREEZE, SHUFFLE = 12, 13, 14

    @classmethod
    def tiles(s):
        t = [(u, v) for u, n in ((1, 9), (2, 9), (3, 9), (4, 4), (5, 3)) for v in range(1, n + 1) for _ in range(4)]
        t += [(u, v) for u in (6, 7) for v in range(1, 5)]
        t += [(u, 0) for u in (8, 9, 10, 11) for _ in range(4)] + [(u, 0) for u in (12, 13, 14) for _ in range(2)]
        return t                                                          # 166 tiles

    @classmethod
    def layout(s):
        """166 places (x, y, layer) for a new game: a heap of up to four layers, symmetrical, different every time.
        The screen has room for 13 columns (1 to 13) in the four middle rows, and for fewer above and below."""
        while True:
            half = [random.choice(c) for c in ((2, 3, 4), (4, 5), (5, 6), (6,))]                 # half width of rows 0-3 (and 7-4)
            places = []
            for z in range(4):
                for y in range(8):
                    h = half[min(y, 7 - y)]
                    places += [(x, y, z) for x in range(7 - h, 8 + h)]
                half = [h - random.choice((1, 1, 2)) for h in half]
            if len(places) >= 166: break
        while len(places) > 166:                     # too many: take pairs away from the edge of the highest layer
            x, y, z = max(places, key=lambda c: (c[2], abs(c[0] - 7) + abs(c[1] - 3.5), c[1]))
            places.remove((x, y, z)); places.remove((14 - x, 7 - y, z))
        return places

    @staticmethod
    def pole(tiles): return ''.join(chr(65 + n) for (x, y, z), (u, v) in sorted(tiles.items(), key=lambda t: t[0][2]) for n in (x, y, z, u, v))

    # ---- rules
    @staticmethod
    def free(tiles, c):
        """nothing on top, and nothing at this height or higher on the left or on the right"""
        x, y, z = c; cols = {-1: False, 0: False, 1: False}
        for (a, b, h) in tiles:
            if b == y and a - x in cols and (h >= z if a != x else h > z): cols[a - x] = True
        return not cols[0] and not (cols[-1] and cols[1])

    @classmethod
    def match(s, a, b):
        if s.WAND in (a[0], b[0]): return not {a[0], b[0]} & {s.FREEZE, s.SHUFFLE}
        return a[0] == b[0] if a[0] in (6, 7) else a == b and a[0] not in (s.FREEZE, s.SHUFFLE)

    @classmethod
    def moves(s, tiles):
        free = [tiles[c] for c in tiles if s.free(tiles, c)]
        if any(t[0] in (s.FREEZE, s.SHUFFLE) for t in free): return True
        return any(s.match(a, b) for a, b in itertools.combinations(free, 2))

    @classmethod
    def deal(s, places, tiles):
        """puts the tiles on the places, with at least one move possible (if there can be one)"""
        for _ in range(60):
            random.shuffle(tiles); d = dict(zip(places, tiles))
            if s.moves(d): break
        return d

    # ---- course of the game
    def meet(s, r):
        MPGame.meet(s, r); s.again(r)

    def again(s, r):                                 # the clients need the tiles before they say "rp"
        r.tiles = s.deal(s.layout(), s.tiles()); r.all(xml('ts', s=s.pole(r.tiles)))

    def start(s, r):
        r.score = [0, 0]; r.lives = [s.LIVES, s.LIVES]
        r.all(xml('sg', t=s.COUNTDOWN * 1000))
        r.turn = r.first; r.live = False
        r.after('turn', s.COUNTDOWN + 2, s.give_turn, r)

    def players_info(s, r):
        for i in (0, 1):
            r.to(i, xml('pi', s=r.score[i], l=r.lives[i]), xml('oi', s=r.score[1 - i], l=r.lives[1 - i]))

    def give_turn(s, r):
        r.live = True; r.found = 0
        r.to(r.turn, xml('pt', t=s.TURN * 1000)); r.to(1 - r.turn, xml('ot', t=s.TURN * 1000))
        s.clock(r, s.TURN + 1.5)                     # the clients start their clock 1.5 s later

    def clock(s, r, seconds):
        r.end = time.monotonic() + seconds
        r.after('turn', seconds, s.turn_over, r)

    def turn_over(s, r):
        if not r.found:
            r.lives[r.turn] -= 1; s.players_info(r)
            if r.lives[r.turn] <= 0: return s.finish(r, 1 - r.turn, idle=True)
        r.turn = 1 - r.turn; s.give_turn(r)

    def play(s, r, i, el, raw):
        if i != r.turn or not r.live: return
        c = [(num(t, 'x', -1), num(t, 'y', -1), num(t, 'z', -1)) for t in el.findall('t')][:2]
        c = list(dict.fromkeys(c))
        if not c or any(p not in r.tiles or not s.free(r.tiles, p) for p in c): return
        t = [r.tiles[p] for p in c]; kind = t[0][0]
        if len(c) == 1:
            if kind not in (s.FREEZE, s.SHUFFLE): return
        elif not s.match(*t): return
        for p in c: del r.tiles[p]
        r.found += 1
        r.all(xml('tr', ''.join(xml('t', x=x, y=y, z=z) for x, y, z in c)))
        left = r.end - time.monotonic()
        if len(c) == 1 and kind == s.FREEZE:
            r.all(xml('fr', t=8000)); s.clock(r, left + 8)
        elif len(c) == 1:
            s.reshuffle(r)
        elif s.WAND not in (t[0][0], t[1][0]):
            r.score[i] += s.COST.get(kind, 0)
            if kind in s.TIME: s.clock(r, left + s.TURN * s.TIME[kind])
        s.players_info(r)
        if not r.tiles: return s.by_score(r)
        if not s.moves(r.tiles):
            r.live = False; r.cancel('turn'); r.all(xml('nm'))
            r.after('turn', 5, s.by_score, r)

    def reshuffle(s, r):
        places = list(r.tiles); r.tiles = s.deal(places, list(r.tiles.values()))
        r.all(xml('ts', s=s.pole(r.tiles)))

    def by_score(s, r):
        a, b = r.score; s.finish(r, None if a == b else int(b > a))

# ================================================================ Funkey fight
class Fight(MPGame):
    PID = '8'; NAME = 'Funkey Fighters'
    RELAY = ('_mv', '_st', '_jm', '_pu', '_ki', '_hb', '_ep', '_jk', '_sa', '_ht', '_hr', '_sr', '_scr', 'bl', 'ul')
    TAGS = RELAY + ('ping', 'rtt')
    HP = 100; WINS = 2; ROUND = 99
    KO, TIME_UP = 0, 1

    def join_info(s, i): return {'p': i + 1}

    # This game never says "rp": a client is ready when it says "rtt" (characters loaded, end of a round shown).
    def start(s, r): r.wins = [0, 0]; s.round(r)

    def round(s, r):
        r.hp = [s.HP, s.HP]; r.fighting = True
        r.all(xml('rd', d=s.ROUND))
        r.after('round', s.ROUND + 5, s.time_up, r)          # the clients show "round n, fight!" first

    def time_up(s, r):
        a, b = r.hp
        if a == b: r.hp[random.randrange(2)] -= 1; a, b = r.hp
        s.round_over(r, int(b > a), s.TIME_UP)

    def round_over(s, r, winner, why):
        r.fighting = False; r.cancel('round'); r.flags.pop('loaded', None); r.wins[winner] += 1
        if r.wins[winner] >= s.WINS: return s.finish(r, winner)
        r.all(xml('ro', p=winner + 1, t=why))

    def play(s, r, i, el, raw):
        t = el.tag
        if t == 'ping': return r.to(i, xml('ping'))
        if t == 'rtt':
            if not r.fighting and r.said('loaded', i): s.round(r)
            return
        if not r.fighting: return
        r.to(1 - i, raw)
        if t == '_hr':                                        # each client counts the damage its own character takes
            try: r.hp[i] -= max(0.0, float(el.get('v', 0)))
            except ValueError: return
            if r.hp[i] <= 0: s.round_over(r, 1 - i, s.KO)

    def outside(s, r, i, el, raw):
        if el.tag == 'ping': r.to(i, xml('ping'))
        elif el.tag == 'rtt' and r.state == 'loading' and r.said('loaded', i): s.begin(r)

    def again(s, r):                                          # the clients have already gone back to their start by themselves
        r.after('again', 1.5, lambda: r.state == 'loading' and s.begin(r))

# ================================================================ Rasteroids
class Rasteroids(MPGame):
    PID = '11'; NAME = 'Rasteroids'; TAGS = ('fs', 'jmp', 'mv', 'ws', 'dc', 'ro', 'tc')
    TURN = 60; LEVELS = 4

    def start(s, r):
        r.levels = random.sample(range(1, s.LEVELS + 1), s.LEVELS); r.round = 0
        r.all(xml('sg', t=s.TURN * 1000, p='0'))
        s.level(r)

    def level(s, r):
        r.since = time.monotonic()
        for i in (0, 1): r.to(i, xml('nr', l=r.levels[r.round % s.LEVELS], c='1' if i == 0 else '0'))
        r.turn = (r.first + r.round) % 2; r.round += 1
        r.after('turn', 2, s.give_turn, r)

    def give_turn(s, r):
        r.flags.pop('dc', None)
        for i in (0, 1): r.to(i, xml('tc', t=int(i == r.turn), p=s.TURN * 1000))
        r.after('turn', s.TURN + 1, s.next, r)

    def next(s, r): r.turn = 1 - r.turn; s.give_turn(r)

    def play(s, r, i, el, raw):
        t = el.tag
        if t == 'dc':                                         # the shot is over; both clients say it when they are done
            if r.said('dc', i): s.next(r)
            elif i == r.turn: r.after('turn', 4, s.next, r)
        elif t == 'ro':                                       # end of a level (go=1) or of the game (go=0), from the player whose turn it was
            if time.monotonic() - r.since < 1.5: return        # said twice
            r.cancel('turn'); r.flags.pop('dc', None)
            if num(el, 'go') == 1: s.level(r)
            else:                                             # he already shows his own result
                r.state = 'over'; r.cancel(); r.flags.clear()
                r.to(1 - i, xml('go', r='0' if el.get('gor') == '0' else '1', a='1', s='0'))
        elif i == r.turn:
            if t in ('fs', 'jmp') and num(el, 'arm', -1) != 0: r.after('turn', 45, s.next, r)
            r.to(1 - i, raw)

    def send_result(s, r, i, code):                           # this game turns 0 and 1 round
        r.to(i, xml('go', r={WIN: LOSE, LOSE: WIN}.get(code, code), a='1', s='0'))

# ================================================================ Lillytadd (dominoes)
BONES = [(a, b) for a in range(7) for b in range(a, 7)]       # id = index, double-six set

class Dominoes(MPGame):
    """The clients count the points; the server deals, draws and says whose turn it is.  Also played against FunkeyBot."""
    PID = '12'; NAME = 'Lillytadd Tiles'; TAGS = ('mv', 'rt')
    TURN = 30; ROUNDS = 3; MISSES = 3

    def start(s, r):
        r.round = 0; r.misses = [0, 0]; s.deal(r)

    def ready(s, r, i):
        if r.between and r.round < s.ROUNDS and r.said('round', i): s.deal(r)

    def deal(s, r):
        r.between = False; r.round += 1; r.flags.pop('round', None)
        ids = list(range(28)); random.shuffle(ids)
        r.hands = [ids[:7], ids[7:14]]; r.yard = ids[14:]; r.ends = None; r.moved = False; r.passes = 0
        for i in (0, 1):
            r.to(i, xml('sg', p=r.players[i].user['id'], t=s.TURN), xml('sd', b=','.join(map(str, r.hands[i]))))
        # the heaviest double starts, else the heaviest tile
        def heavy(h): return max((BONES[b][0] == BONES[b][1], sum(BONES[b]), BONES[b][1]) for b in h)
        r.turn = 0 if heavy(r.hands[0]) > heavy(r.hands[1]) else 1
        r.after('turn', 2, s.give_turn, r)

    @staticmethod
    def playable(hand, ends):
        if ends is None: return list(hand)
        return [b for b in hand if ends[0] in BONES[b] or ends[1] in BONES[b]]

    def give_turn(s, r):
        """a player who cannot play draws until he can; when nothing is left to draw he passes"""
        r.flags.pop('rt', None); r.moved = False
        i = r.turn; hand = r.hands[i]; drawn = []
        while r.yard and not s.playable(hand, r.ends): b = r.yard.pop(); hand.append(b); drawn.append(b)
        if drawn:
            r.to(i, xml('nb', b=','.join(map(str, drawn)))); r.to(1 - i, xml('br', n=len(drawn)))
        if not s.playable(hand, r.ends):
            r.passes += 1
            if r.passes >= 2: return s.end_round(r)
            r.turn = 1 - i; return s.give_turn(r)
        r.passes = 0
        for k in (0, 1): r.to(k, xml('nt', p=r.players[i].user['id']))
        r.after('turn', s.TURN + 2, s.missed, r)
        bot = getattr(r.players[i], 'plays', None)
        if bot: r.after('bot', random.uniform(1.5, 3.5), s.bot_play, r, i)

    def missed(s, r):
        r.misses[r.turn] += 1
        if r.misses[r.turn] >= s.MISSES: return s.finish(r, 1 - r.turn, idle=True)
        r.turn = 1 - r.turn; s.give_turn(r)

    def place(s, r, b, left):
        x, y = BONES[b]
        if r.ends is None: r.ends = [x, y]; return True
        e = 0 if left else 1
        if r.ends[e] not in (x, y): return False
        r.ends[e] = y if r.ends[e] == x else x
        return True

    def play(s, r, i, el, raw):
        if el.tag == 'mv':
            b = num(el, 'b', -1); left = el.get('s', '') in ('1', 'true')
            if i != r.turn or r.moved or b not in r.hands[i] or not s.place(r, b, left): return
            s.moved(r, i, b, left)
        elif el.tag == 'rt' and r.moved and r.said('rt', i): s.next(r)

    def moved(s, r, i, b, left):
        r.hands[i].remove(b); r.moved = True; r.misses[i] = 0
        r.all(xml('mv', b=b, s=int(left), p=r.players[i].user['id']))
        for k in (0, 1):
            if getattr(r.players[k], 'plays', None): r.said('rt', k)
        r.after('turn', 5, s.next, r)

    def next(s, r):
        if not r.moved: return
        if not r.hands[r.turn]: return s.end_round(r)
        r.turn = 1 - r.turn; s.give_turn(r)

    def end_round(s, r):
        r.cancel('turn', 'bot'); r.between = True; r.moved = False
        for i in (0, 1): r.to(i, xml('ed', o=','.join(map(str, r.hands[1 - i]))))
        for k in (0, 1):
            if getattr(r.players[k], 'plays', None): r.said('round', k)
        if r.round >= s.ROUNDS: r.after('turn', 4, s.finish, r, 0)        # each client compares the points itself

    # ---- FunkeyBot
    def bot_joined(s, sess, bid, av):
        r = s.rooms.get(bid) or s.room_of(sess)
        if not r or r.closed or len(r.players) != 1: return
        with r.lock:
            r.players.append(s.hub.bot); r.pr.append(r.pr[0]); s.meet(r); r.said('ready', 1)

    def play_again(s, r, i):
        MPGame.play_again(s, r, i)
        if r.state == 'over' and len(r.players) == 2 and getattr(r.players[1], 'plays', None): MPGame.play_again(s, r, 1)
    def again(s, r):
        if getattr(r.players[1], 'plays', None): r.said('ready', 1)

    def bot_play(s, r, i):
        b = max(s.playable(r.hands[i], r.ends), key=lambda k: sum(BONES[k])); left = False
        if r.ends:
            sides = [e for e in (0, 1) if r.ends[e] in BONES[b]]; left = random.choice(sides) == 0
        s.place(r, b, left); s.moved(r, i, b, left)

GAMES = (Boxing, Mahjong, Soccer, Pool, Fight, ChineseCheckers, Rasteroids, Dominoes)
