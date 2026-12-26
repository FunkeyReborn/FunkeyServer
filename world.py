"""Players in the worlds: who stands where in Funkeystown and the other zones.

The original game only shares positions inside a crib or a chat room.  mods/worldplayers.as sends the node the player stands on; this plugin relays it
to the players of the same zone, who draw him.  Without the mod nothing is sent and nothing is received.

  game -> server   <wp z="city" x="12" y="7" f="00000047"/>  I am here          <wl/>  I left the world
  server -> game   <wpm id="1001" n="Name" x="12" y="7" z="city" f="00000047"/>   <wpx id="1001"/>
"""
import re, threading

PID = '14'
ZONE, NODE, FUNKEY = r'[A-Za-z0-9_]{1,24}', r'-?\d{1,4}', r'[0-9A-Fa-f]{8}'


def q(v): return '"' + str(v).replace('&', '&amp;').replace('"', '&quot;').replace('<', '&lt;') + '"'
def wrap(inner): return '<h%s_0>%s</h%s_0>' % (PID, inner, PID)


class World:
    """a Game plugin (see mpserver.Game)"""
    def __init__(s, hub):
        s.hub = hub; s.lock = threading.RLock(); s.where = {}        # session -> (zone, the <wpm/> that says where he is)

    def handles(s, sess, tag, parts): return tag in ('wp', 'wl') and len(parts) > 2 and parts[2] == PID

    def _zone(s, zone, but): return [(o, m) for o, (z, m) in s.where.items() if z == zone and o is not but]

    def _leave(s, sess):
        old = s.where.pop(sess, None)
        if old:
            for o, _ in s._zone(old[0], sess): o.send(wrap('<wpx id=%s/>' % q(sess.user['id'])))

    def on_message(s, sess, el, parts, raw):
        with s.lock:
            if el.tag == 'wl': return s._leave(sess)
            v = [el.get(k, '') for k in ('z', 'x', 'y', 'f')]
            if not all(re.fullmatch(p, x) for p, x in zip((ZONE, NODE, NODE, FUNKEY), v)): return
            zone, x, y, f = v
            old = s.where.get(sess)
            if old and old[0] != zone: s._leave(sess); old = None
            me = '<wpm id=%s n=%s x=%s y=%s z=%s f=%s/>' % tuple(map(q, (sess.user['id'], sess.name(), x, y, zone, f)))
            s.where[sess] = (zone, me)
            others = s._zone(zone, sess)
            for o, _ in others: o.send(wrap(me))
            if not old:
                for _, m in others: sess.send(wrap(m))

    def session_closed(s, sess):
        if sess.user:
            with s.lock: s._leave(sess)
