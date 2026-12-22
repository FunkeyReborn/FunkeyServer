# Server plugins

FunkeyServer loads Python plugins at start. A plugin answers XML messages addressed to its own **plugin id**; the game side
is a mod that uses `ModAPI.net` (see the [SDK chapter](https://github.com/FunkeyReborn/SDK/blob/main/docs/08-server-plugins.md)).

## Where to put them

* `plugins/` next to `funkeyserver.py` (the folder you start the server from),
* `<data>/plugins/`,
* any folder given with `--plugins DIR` (repeatable).

Files starting with `_` are ignored. Plugin data is stored in `<data>/plugin_data/plugin_<id>.json`.

## Writing one

```python
from fkplugins import Plugin, esc

class Hello(Plugin):
    id = '40'                  # numeric, 30-99 (below 30: the game's own plugins; 2, 7, 10, 12 are refused)
    tags = ('hello',)          # XML tags handled

    def on_message(self, sess, tag, el, bid, raw):
        self.api.reply(sess, bid, '<hello who="%s"/>' % esc(self.api.name(sess)))
```

The client sends `<hello/>` on plugin 40 and gets `<h40_BID><hello who="..."/></h40_BID>` back. Optional hooks: `on_login(sess)`, `on_close(sess)`.

`self.api` offers `reply`, `broadcast`, `players`, `name`, `uid`, `find`, `load`/`save` (JSON) and `log`; see
[`fkplugins.py`](../fkplugins.py). An exception in a plugin is logged and never reaches the server; a plugin that cannot load
(syntax error, id already used, no id) is skipped with a line in the log.

Examples: [`examples/plugins/hello.py`](../examples/plugins/hello.py), [`shout.py`](../examples/plugins/shout.py). Try them:

```
py funkeyserver.py --plugins examples/plugins
```

## Safety

Plugins run with the server's rights: install only plugins you have read. Never trust client input (limit sizes, validate), always escape
text put in XML with `esc()`.
