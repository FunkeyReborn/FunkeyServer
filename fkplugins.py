"""Server plugins: drop a .py file in the plugins folder and the server loads it at start.

A plugin file defines one or more classes derived from `Plugin`:

    from fkplugins import Plugin

    class Hello(Plugin):
        id = '40'                       # plugin id used on the wire (<h40_BID>...); pick 30-99, ids below 30 are the game's own
        tags = ('hello',)               # message tags this plugin answers to
        def on_message(self, sess, tag, el, bid, raw):
            self.api.reply(sess, bid, '<hello who="%s"/>' % self.api.name(sess))

Everything a plugin may do goes through `self.api` (see `PluginAPI`).  A plugin that raises is logged and skipped:
it can never take the server down.
"""
import importlib.util, json, os, sys, threading

CORE_IDS = {str(n) for n in range(1, 14)}       # accounts, chat, profile, trunk and the multiplayer games: built in


def esc(v):
    return str(v).replace('&', '&amp;').replace('"', '&quot;').replace('<', '&lt;').replace('>', '&gt;')


class Plugin:
    """Base class of a server plugin."""
    id = None            # wire id, as a string
    tags = ()            # XML tags handled
    name = None          # display name (default: class name)

    def __init__(self, api):
        self.api = api

    def on_message(self, sess, tag, el, bid, raw):
        """a client sent <tag .../> to this plugin; el is the parsed XML element, bid the message channel"""

    def on_login(self, sess):
        """a player logged in (account or guest)"""

    def on_close(self, sess):
        """a player's connection closed"""


class PluginAPI:
    """what a plugin is allowed to use"""
    def __init__(self, hub, plugin_id, datadir):
        self.hub = hub; self.plugin_id = str(plugin_id); self._dir = datadir
        self._lock = threading.Lock()

    # --- messages
    def reply(self, sess, bid, inner):
        """send <hPID_BID>inner</hPID_BID> to one player"""
        sess.send('<h%s_%s>%s</h%s_%s>' % (self.plugin_id, bid, inner, self.plugin_id, bid))

    def broadcast(self, bid, inner, skip=None):
        """the same message to every logged-in player"""
        for s in self.players():
            if s is not skip: self.reply(s, bid, inner)

    # --- players
    def players(self):
        with self.hub.lock:
            return [s for s in list(self.hub.sessions) if getattr(s, 'user', None)]

    def name(self, sess):
        return sess.name()

    def uid(self, sess):
        return str(sess.user['id']) if sess.user else ''

    def find(self, name):
        n = str(name).lower()
        for s in self.players():
            if s.name().lower() == n: return s
        return None

    # --- storage: one JSON file per plugin, in <data>/plugins/<id>.json
    def load(self, default=None):
        try:
            with open(self._path(), encoding='utf-8') as f: return json.load(f)
        except (OSError, ValueError):
            return {} if default is None else default

    def save(self, data):
        with self._lock:
            os.makedirs(self._dir, exist_ok=True)
            tmp = self._path() + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f: json.dump(data, f, indent=1, ensure_ascii=False)
            os.replace(tmp, self._path())

    def _path(self):
        return os.path.join(self._dir, 'plugin_%s.json' % self.plugin_id)

    def log(self, *a):
        self.hub.log('plugin %s:' % self.plugin_id, *a)


class PluginGame:
    """adapter: lets the hub treat a Plugin as one of its games (see mpserver.Game)"""
    def __init__(self, hub, plugin, api):
        self.hub = hub; self.plugin = plugin; self.api = api

    def handles(self, sess, tag, parts):
        return tag in self.plugin.tags and len(parts) > 2 and parts[2] == self.plugin.id

    def on_message(self, sess, el, parts, raw):
        bid = parts[3] if len(parts) > 3 and parts[3] else '0'
        self._call('on_message', sess, el.tag, el, bid, raw)

    def session_closed(self, sess):
        self._call('on_close', sess)

    def _call(self, fn, *a):
        try: getattr(self.plugin, fn)(*a)
        except Exception as e:
            self.api.log('%s.%s failed: %r' % (type(self.plugin).__name__, fn, e))


def load_plugins(hub, folders, datadir=None):
    """load every plugins/*.py of `folders` (list of paths); returns the list of loaded Plugin instances"""
    datadir = datadir or os.path.join(hub.dir, 'plugins')
    if not hasattr(hub, 'plugins'): hub.plugins = []
    loaded = []
    for folder in folders:
        if not folder or not os.path.isdir(folder): continue
        if folder not in sys.path: sys.path.insert(0, folder)
        for fn in sorted(os.listdir(folder)):
            if not fn.endswith('.py') or fn.startswith('_'): continue
            path = os.path.join(folder, fn)
            try:
                spec = importlib.util.spec_from_file_location('fkplugin_' + fn[:-3], path)
                mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
            except Exception as e:
                hub.log('plugins: cannot load %s: %r' % (fn, e)); continue
            for obj in list(vars(mod).values()):
                if not (isinstance(obj, type) and issubclass(obj, Plugin) and obj is not Plugin and obj.__module__ == mod.__name__):
                    continue
                pid = str(obj.id) if obj.id is not None else ''
                if not pid.isdigit():
                    hub.log('plugins: %s.%s has no numeric id, skipped' % (fn, obj.__name__)); continue
                if pid in CORE_IDS or pid in hub.games:
                    hub.log('plugins: id %s of %s is already used, skipped' % (pid, obj.__name__)); continue
                try:
                    api = PluginAPI(hub, pid, datadir)
                    inst = obj.__new__(obj); obj.__init__(inst, api)
                    inst.id = pid
                except Exception as e:
                    hub.log('plugins: %s failed to start: %r' % (obj.__name__, e)); continue
                hub.games[pid] = PluginGame(hub, inst, api)
                hub.plugins.append(inst); loaded.append(inst)
                hub.log('plugins: loaded %s (id %s, tags %s)' % (inst.name or obj.__name__, pid, ','.join(inst.tags) or '-'))
    return loaded

