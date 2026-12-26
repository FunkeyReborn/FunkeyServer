"""FunkeyReborn's automatic login: a free name becomes an account.  py tests/test_autologin.py"""
import os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import mpserver

fails = 0
def check(name, ok):
    global fails
    print(('  ok   ' if ok else '  FAIL ') + name); fails += not ok

d = tempfile.mkdtemp()
def login(hub, name, pw):
    got = []
    s = hub.new_session(lambda b: got.append(b.decode().rstrip('\0')))
    s.feed(('<a_lru n="%s" p="%s" d="" a="" c="" />\0' % (name, pw)).encode())
    return s, got[0]

hub = mpserver.Hub(d, log=lambda *a: None)
a, r = login(hub, 'Leo', 'fk-aaa'); check('a free name is registered', 'r="0"' in r and not a.guest)
uid = a.user['id']; hub.drop(a)
hub = mpserver.Hub(d, log=lambda *a: None)
a, r = login(hub, 'Leo', 'fk-aaa'); check('same account after a restart', not a.guest and a.user['id'] == uid)
b, r = login(hub, 'Leo', 'fk-bbb'); check('somebody else gets a guest name, not the account', b.guest and b.user['name'] == 'Leo2')
hub.register('Old', 'local', any_name=True)
o, r = login(hub, 'Old', 'fk-ccc'); check('an account made with "local" is taken over', not o.guest and o.user['name'] == 'Old')
g, r = login(hub, 'Zed', 'local'); check('an older launcher stays a guest', g.guest)
print('ALL OK' if not fails else '%d FAILED' % fails); sys.exit(1 if fails else 0)
