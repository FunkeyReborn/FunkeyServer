"""Server side of the Chat plugin (plugin 2): shared lobbies, crib visits, presence, messages.

The logic follows what the community servers found out about the protocol (Terra by kleineluka, A1Emu by GittyMac),
written again here for the FunkeyReborn local server.

Messages (game -> server), answered / relayed as <h2_BID>...</h2_BID>:
  jn  join a room    <jn t="TYPE" id="ROOM"><pr f="FUNKEY" dl="..."/></jn>  -> <jn r="0" id="ROOM"/>, then <pj>/<cp> (players) and <on id/>
  cr  create my crib room (I am the host)                                   -> <cr mx="6" id="crib_UID"/>
  lv  leave the room                      -> the others get <pd id="UID"/> (<of id="UID"/> if the player disconnected)
  ms  chat message                        -> everybody in the room gets <ms n="NAME" m="TEXT"/>
  cp  change my properties (Funkey, outfit) -> the room gets <cp><pr .../></cp>
  ko  the host kicks a player (u="UID")   -> the kicked player gets <ko id="UID"/>
  se  special event (raw <se> relayed to the others)
  mv od pi ri ia pl   world synchronisation, relayed to the others with id="SENDER"
Rooms: "lobby_TYPE" is shared by everybody who asks for that type; "crib_UID" belongs to its host and closes when he leaves.
"""
import xml.etree.ElementTree as ET

PID = '2'
MAX_CRIB_GUESTS = 6
SYNC = ('mv', 'od', 'pi', 'ri', 'ia', 'pl')
TAGS = ('jn', 'cr', 'lv', 'ms', 'cp', 'ko', 'se') + SYNC


def q(v): return '"' + str(v).replace('&', '&amp;').replace('"', '&quot;').replace('<', '&lt;') + '"'
def tag(name, inner='', **a):
    at = ''.join(' %s=%s' % (k, q(v)) for k, v in a.items())
    return '<%s%s>%s</%s>' % (name, at, inner, name) if inner else '<%s%s/>' % (name, at)
def wrap(bid, inner): return '<h%s_%s>%s</h%s_%s>' % (PID, bid, inner, PID, bid)


class Chat:
    """a Game plugin (see mpserver.Game)"""
    def __init__(s, hub):
        s.hub = hub
        s.rooms = {}          # room id -> {'type', 'host' (uid or None), 'users': {uid: member}}
        s.where = {}          # id(session) -> room id

    # ---- plumbing
    def handles(s, sess, tag_, parts):
        return tag_ in TAGS and len(parts) > 2 and parts[2] == PID

    def bid_of(s, parts): return parts[3] if len(parts) > 3 and parts[3] else '0'

    def pr(s, m): return tag('pr', f=m['f'], uid=m['uid'], n=m['n'], dl=m['dl'])

    def room_of(s, sess):
        rid = s.where.get(id(sess)); return rid, s.rooms.get(rid)

    def to_others(s, rid, text_for, skip=None):
        room = s.rooms.get(rid)
        if not room: return
        for uid, m in list(room['users'].items()):
            if m['s'] is not skip:
                m['s'].send(text_for(m))

    # ---- rooms
    def find_or_create(s, rtype, sess):
        if rtype == 'crib':
            rid = 'crib_' + sess.user['id']
            s.rooms.setdefault(rid, {'type': 'crib', 'host': sess.user['id'], 'users': {}})
            return rid
        rid = 'lobby_' + rtype
        s.rooms.setdefault(rid, {'type': rtype, 'host': None, 'users': {}})
        return rid

    def remove(s, sess, disconnected=False):
        rid, room = s.room_of(sess)
        s.where.pop(id(sess), None)
        if not room or not sess.user: return
        uid = sess.user['id']
        if room['users'].pop(uid, None) is None: return
        ttag = 'of' if disconnected else 'pd'
        s.to_others(rid, lambda m: wrap(rid, tag(ttag, id=uid)))
        if room['host'] == uid:                         # the host leaves his crib: it closes and everybody is sent out
            s.rooms.pop(rid, None)                      # forget the room first, then tell the guests
            for m in list(room['users'].values()):
                s.where.pop(id(m['s']), None)
                m['s'].send(wrap(rid, tag('cd', id=uid)))
        elif not room['users'] and not rid.startswith('lobby_'):
            s.rooms.pop(rid, None)

    def add(s, sess, rid, f, dl):
        room = s.rooms[rid]; uid = sess.user['id']
        m = {'s': sess, 'uid': uid, 'n': sess.user['name'], 'f': f, 'dl': dl}
        known = uid in room['users']
        room['users'][uid] = m
        s.where[id(sess)] = rid
        if not known:
            p = s.pr(m)
            s.to_others(rid, lambda o: wrap(rid, tag('pj', p)) + '\0' + wrap(rid, tag('cp', p)) + '\0' + wrap(rid, tag('on', id=uid)), skip=sess)
        return m

    # ---- handlers
    def on_message(s, sess, el, parts, raw):
        if not sess.user: return
        bid = s.bid_of(parts)
        t = el.tag
        if t == 'jn': return s.t_jn(sess, el, bid)
        if t == 'cr': return s.t_cr(sess, el, bid)
        rid, room = s.room_of(sess)
        if t == 'lv': return s.remove(sess)
        if not room: return
        uid = sess.user['id']
        if t == 'ms':
            msg = wrap(bid, tag('ms', n=sess.user['name'], m=(el.get('m') or '')[:200]))
            for m in list(room['users'].values()): m['s'].send(msg)       # everybody, the sender included
        elif t == 'cp':
            pr = el.find('pr'); me = room['users'].get(uid)
            if me is None: return
            if pr is not None:
                me['f'] = pr.get('f', me['f']); me['dl'] = pr.get('dl', me['dl'])
            msg = wrap(rid, tag('cp', s.pr(me)))
            for m in list(room['users'].values()): m['s'].send(msg)
        elif t == 'ko':
            if room['host'] != uid: return
            target = room['users'].get(el.get('u', ''))
            if not target or target['uid'] == uid: return
            target['s'].send(wrap(rid, tag('ko', id=target['uid'])))
            room['users'].pop(target['uid'], None); s.where.pop(id(target['s']), None)
            s.to_others(rid, lambda m: wrap(rid, tag('pd', id=target['uid'])))
        elif t == 'se':
            body = raw[:raw.rfind('>') + 1] if '#' in raw else raw
            s.to_others(rid, lambda m: wrap(bid, body), skip=sess)
        elif t in SYNC:
            a = dict(el.attrib); a['id'] = uid
            s.to_others(rid, lambda m: wrap(bid, tag(t, **a)), skip=sess)

    def t_jn(s, sess, el, bid):
        rtype = el.get('t') or '2'
        target = (el.get('id') or '').strip()
        pr = el.find('pr'); pr = pr if pr is not None else ET.Element('pr')
        f, dl = pr.get('f', 'unknown'), pr.get('dl', '0| | ')
        if target in s.rooms: rid = target
        elif rtype == '0' or target.startswith('crib_'):
            return sess.send(wrap(bid, tag('jn', r='1')))               # that crib is not open
        else: rid = s.find_or_create(rtype, sess)
        room = s.rooms[rid]
        if room['type'] == 'crib' and room['host'] != sess.user['id'] and len(room['users']) > MAX_CRIB_GUESTS:
            return sess.send(wrap(bid, tag('jn', r='1')))
        if s.where.get(id(sess)) not in (None, rid): s.remove(sess)
        s.add(sess, rid, f, dl)
        sess.send(wrap(bid, tag('jn', r='0', id=rid)))
        players = ''.join(s.pr(m) for m in room['users'].values())
        sess.send(wrap(rid, tag('pj', players)))
        sess.send(wrap(rid, tag('cp', players)))
        for uid in room['users']:
            if uid != sess.user['id']: sess.send(wrap(rid, tag('on', id=uid)))

    def t_cr(s, sess, el, bid):
        rid = s.find_or_create('crib', sess)
        pr = el.find('pr'); pr = pr if pr is not None else ET.Element('pr')
        s.add(sess, rid, pr.get('f', 'unknown'), pr.get('dl', '0| | '))
        sess.send(wrap(bid, tag('cr', mx=MAX_CRIB_GUESTS, id=rid)))

    def session_closed(s, sess): s.remove(sess, disconnected=True)
