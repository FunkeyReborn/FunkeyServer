"""Smallest useful plugin: answers <hello/> and counts how many times each player said it.

Copy this file into the `plugins` folder of the server (or use --plugins DIR), restart the server.
In a mod:   ModAPI.net.on("40", "hello", function(x){ ... });   ModAPI.net.send("40", "<hello/>");
"""
from fkplugins import Plugin, esc


class Hello(Plugin):
    id = '40'
    tags = ('hello',)

    def __init__(self, api):
        super().__init__(api)
        self.counts = api.load()                      # {player name: count}, kept in <data>/plugin_data

    def on_message(self, sess, tag, el, bid, raw):
        who = self.api.name(sess)
        self.counts[who] = self.counts.get(who, 0) + 1
        self.api.save(self.counts)
        self.api.reply(sess, bid, '<hello who="%s" n="%d" online="%d"/>' % (esc(who), self.counts[who], len(self.api.players())))

    def on_login(self, sess):
        self.api.log(self.api.name(sess), 'logged in')
