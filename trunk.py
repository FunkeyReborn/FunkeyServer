"""Server side of the Funkey Trunk (plugin 10): Angus' Lab shop, familiars, moods, jammers, cleaning stations.

Messages (game -> server, answered as <h10_0><tag .../></h10_0>):
  gua   user assets (familiars / jammers / moods owned, read from the profile)     glb  loot balance
  gfl gjl gml gcl gil grl   catalog of familiars / jammers / moods / cleaning stations / items
  gsl   splash (specials)                       gutc  number of transactions       gut  transaction list
  asp   asset parameter (familiar start, jammers used)
  bf bj bm bc bi br   buy a familiar / jammer pack / mood / cleaning station / item  -> balance
Everything is free, unless fair play is on (fairplay.py): then the money is earned by playing.  The catalog (trunk_catalog.json) lists the item ids the game ships in Game\\trunk and Game\\items.
"""
import os, json, re, time
import fairplay
import xml.etree.ElementTree as ET

LOOT = 99999                      # what the shop shows; buying never costs anything
HERE = os.path.dirname(os.path.abspath(__file__))
CAT = json.load(open(os.path.join(HERE, 'trunk_catalog.json'), encoding='utf-8'))
JAMMER_RID = '80014a'
JAMMER_QTYS = [1, 5, 10, 25, 50, 100]
FAMILIAR_COST, FAMILIAR_DISCOUNT, FAMILIAR_HOURS = 100, 50, 720
MOOD_COST = CLEAN_COST = ITEM_COST = 100
JAMMER_COST = 10

def q(v): return '"' + str(v).replace('&', '&amp;').replace('"', '&quot;').replace('<', '&lt;') + '"'
def tag(name, **a): return '<%s%s/>' % (name, ''.join(' %s=%s' % (k, q(v)) for k, v in a.items()))

class Trunk:
    """a Game plugin (see mpserver.Game)"""
    TAGS = ('gua', 'glb', 'gfl', 'gjl', 'gml', 'gcl', 'gil', 'grl', 'gsl', 'gutc', 'gut', 'asp', 'bf', 'bj', 'bm', 'bc', 'bi', 'br')
    def __init__(s, hub): s.hub = hub; s.mem = {}
    def handles(s, sess, tag, parts): return tag in s.TAGS and (len(parts) < 3 or parts[2] in ('10', ''))
    def on_message(s, sess, el, parts, raw):
        fn = getattr(s, 't_' + el.tag)
        sess.send('<h10_0>%s</h10_0>' % fn(sess, el))
    def session_closed(s, sess): s.mem.pop(id(sess), None)

    # ---- per-player shop state (jammers, transactions); guests keep it for the session only
    def _file(s, sess):
        return os.path.join(s.hub.dir, 'profiles', sess.user['name'].lower(), 'trunk.json')
    def state(s, sess):
        if sess.guest or not sess.user: return s.mem.setdefault(id(sess), {'jt': 0, 'ju': 0, 'n': 0, 'hist': ''})
        try: return json.load(open(s._file(sess), encoding='utf-8'))
        except (OSError, ValueError): return {'jt': 0, 'ju': 0, 'n': 0, 'hist': ''}
    def save(s, sess, st):
        if sess.guest or not sess.user: s.mem[id(sess)] = st; return
        p = s._file(sess); os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, 'w', encoding='utf-8') as f: json.dump(st, f)

    def profile(s, sess):
        try:
            p = os.path.join(s.hub.dir, 'profiles', sess.user['name'].lower(), 'profile')
            return ET.fromstring(open(p, encoding='utf-8').read())
        except Exception: return None

    # ---- catalog
    def t_gfl(s, sess, el):
        return '<gfl>' + ''.join(tag('f', rid=r, id=i, c=FAMILIAR_COST, dc=FAMILIAR_COST if fairplay.on(s.hub) else FAMILIAR_DISCOUNT, h=FAMILIAR_HOURS, d='') for i, r in enumerate(CAT['familiars'])) + '</gfl>'
    def t_gjl(s, sess, el):
        return '<gjl>' + ''.join(tag('j', rid=JAMMER_RID, id=i, c=JAMMER_COST * n, q=n, d='') for i, n in enumerate(JAMMER_QTYS)) + '</gjl>'
    def t_gml(s, sess, el):
        return '<gml>' + ''.join(tag('m', rid=r, id=i, c=MOOD_COST, q=1, d='') for i, r in enumerate(CAT['moods'])) + '</gml>'
    def t_gcl(s, sess, el):
        return '<gcl>' + ''.join(tag('c', rid=r, id=i, c=CLEAN_COST, q=1, d='') for i, r in enumerate(CAT['cleanings'])) + '</gcl>'
    def t_gil(s, sess, el):
        return '<gil>' + ''.join(tag('i', rid=r, id=i, c=ITEM_COST, q=1, d='') for i, r in enumerate(CAT['items'])) + '</gil>'
    def t_gsl(s, sess, el): return '<gsl/>'
    def t_grl(s, sess, el): return '<grl/>'           # crib rooms for sale: none (the game would need their room data)
    def t_glb(s, sess, el): return tag('glb', b=s.loot(sess))

    # ---- what the player owns
    def t_gua(s, sess, el):
        out = '<gua>'; st = s.state(sess); root = s.profile(sess) if not sess.guest else None
        if root is not None:
            tr = root.find('trunk')
            if tr is not None:
                for f in (tr.find('familiars') or []):
                    try: mins = int(f.get('time', '0')) // 60
                    except ValueError: mins = 0
                    out += tag('f', id=f.get('id', ''), p=f.get('start', ''), c=mins)
                if st.get('jt', 0) > 0: out += tag('j', id=JAMMER_RID, p=st.get('ju', 0), c=st['jt'])
                for m in (tr.find('moods') or []): out += tag('m', id=m.get('id', ''))
                return out + '</gua>'
        if st.get('jt', 0) > 0: out += tag('j', id=JAMMER_RID, p=st.get('ju', 0), c=st['jt'])
        return out + '</gua>'

    def t_gutc(s, sess, el): return tag('gutc', c=s.state(sess).get('n', 0))
    def t_gut(s, sess, el): return '<gut>' + s.state(sess).get('hist', '') + '</gut>'

    def t_asp(s, sess, el):
        if el.get('id') == JAMMER_RID:
            st = s.state(sess)
            try: st['ju'] = int(el.get('p', '0'))
            except ValueError: pass
            s.save(sess, st)
        return '<asp/>'

    # ---- buying: free, except with fair play (fairplay.py), where the money of the lab is earned by playing
    def _folder(s, sess): return os.path.join(s.hub.dir, 'profiles', sess.user['name'].lower())
    def loot(s, sess):
        if not fairplay.on(s.hub): return LOOT
        return 0 if sess.guest or not sess.user else fairplay.wallet(s.hub, s._folder(sess))
    def _buy(s, sess, el, reply, kind, rids, cost):
        try: i = int(el.get('id', '-1'))
        except ValueError: i = -1
        fair = fairplay.on(s.hub)
        if not 0 <= i < len(rids):
            return tag('glb', b=s.loot(sess)) if fair else tag(reply, id=el.get('id', ''), b=LOOT)
        if kind == 'j': cost = JAMMER_COST * JAMMER_QTYS[i]
        # the game gives the thing as soon as it reads the answer of the purchase: a refusal must be another message
        if fair:
            if sess.guest or not sess.user or not fairplay.spend(s.hub, s._folder(sess), cost): return tag('glb', b=s.loot(sess))
            if kind in ('f', 'i'): fairplay.allow(s._folder(sess), items=int(kind == 'i'), familiars=int(kind == 'f'))
        st = s.state(sess)
        if kind == 'j': st['jt'] = st.get('jt', 0) + JAMMER_QTYS[i]
        st['n'] = st.get('n', 0) + 1
        rid = JAMMER_RID if kind == 'j' else rids[i]
        left = s.loot(sess)
        st['hist'] = st.get('hist', '') + tag('t', id=i, rid=rid, d=time.strftime('%m/%d/%Y %H:%M'), c=cost, b=left)
        s.save(sess, st)
        s.hub.log('mp: trunk purchase', sess.name(), kind, rid)
        return tag(reply, id=i, b=left)
    def t_bf(s, sess, el): return s._buy(sess, el, 'bf', 'f', CAT['familiars'], FAMILIAR_COST)
    def t_bj(s, sess, el): return s._buy(sess, el, 'bj', 'j', JAMMER_QTYS, 0)
    def t_bm(s, sess, el): return s._buy(sess, el, 'bm', 'm', CAT['moods'], MOOD_COST)
    def t_bc(s, sess, el): return s._buy(sess, el, 'bc', 'c', CAT['cleanings'], CLEAN_COST)
    def t_bi(s, sess, el): return s._buy(sess, el, 'bi', 'i', CAT['items'], ITEM_COST)
    def t_br(s, sess, el): return tag('br', id=el.get('id', ''), b=s.loot(sess))
