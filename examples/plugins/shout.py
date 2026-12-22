"""Second example: <shout t="..."/> is relayed to every player online (a server-wide message)."""
from fkplugins import Plugin, esc


class Shout(Plugin):
    id = '41'
    tags = ('shout',)

    def on_message(self, sess, tag, el, bid, raw):
        text = (el.get('t') or '')[:120]
        if text: self.api.broadcast(bid, '<shout n="%s" t="%s"/>' % (esc(self.api.name(sess)), esc(text)))
