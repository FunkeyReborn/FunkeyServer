"""The world presence plugin: who sees whom.  py tests/test_world.py"""
import os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import mpserver

fails = 0
def check(name, ok):
    global fails
    print(('  ok   ' if ok else '  FAIL ') + name); fails += not ok

hub = mpserver.Hub(tempfile.mkdtemp(), log=lambda *a: None)
def player(name):
    got = []
    s = hub.new_session(lambda b: got.append(b.decode().rstrip('\0')))
    s.feed(b'<a_lru n="%s" p="local" d="" a="" c="" />\0' % name.encode()); got.clear()
    return s, got
def at(s, z, x=1, y=2): s.feed(('<wp z="%s" x="%d" y="%d" f="00000047" />1|1|14|0#\0' % (z, x, y)).encode())

(a, ga), (b, gb), (c, gc) = player('Ann'), player('Bob'), player('Cat')
at(a, 'city'); check('nobody to see at first', ga == [])
at(b, 'city', 5, 6)
check('the one already there learns of the newcomer', len(ga) == 1 and 'n="Bob"' in ga[0] and ga[0].startswith('<h14_0><wpm '))
check('the newcomer learns who is there', len(gb) == 1 and 'n="Ann"' in gb[0])
at(c, 'lava'); check('other zones see nothing', gc == [] and len(ga) == 1)
at(b, 'city', 6, 6); check('a step is relayed', len(ga) == 2 and 'x="6"' in ga[1])
at(b, 'lava'); check('leaving a zone removes him there', ga[-1].startswith('<h14_0><wpx '))
check('and shows him in the new one', gc and 'n="Bob"' in gc[0])
hub.drop(b); check('a disconnection removes him', gc[-1].startswith('<h14_0><wpx '))
n = len(ga); c.feed(b'<wp z="city" x="abc" y="1" f="00000047" />1|1|14|0#\0'); check('bad values are ignored', len(ga) == n)
print('ALL OK' if not fails else '%d FAILED' % fails); sys.exit(1 if fails else 0)
