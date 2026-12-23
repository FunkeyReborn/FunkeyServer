"""FunkeyServer - a standalone local server for U.B. Funkeys (Arkone protocol).  Pure Python 3.10+, no dependency.

    py funkeyserver.py                         start with ./data and the default port (7777)
    py funkeyserver.py --port 80 --name Home   see --help for everything
"""
import argparse, os, signal, sys, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import adminpanel, mpnet, mpserver
from standalone import ArkServer


def main(argv=None):
    ap = argparse.ArgumentParser(description='Standalone U.B. Funkeys server (Arkone protocol).')
    ap.add_argument('--data', default=os.path.join(os.getcwd(), 'data'), help='folder for accounts, profiles and server.json (default ./data)')
    ap.add_argument('--bind', default='0.0.0.0', help='address to listen on (default all; 127.0.0.1 = this PC only)')
    ap.add_argument('--port', type=int, help='TCP port (default from server.json, 7777; the original game uses 80)')
    ap.add_argument('--name', help='server name'); ap.add_argument('--motd', help='message of the day')
    ap.add_argument('--password', help='password for FunkeyReborn launchers (raw and web clients use the game login)')
    ap.add_argument('--max-players', type=int, help='player limit (default 8)')
    ap.add_argument('--host-name', default='a1.mattel.com', help='server name the game is told to use for its other services')
    ap.add_argument('--no-discovery', action='store_true', help='do not answer LAN discovery broadcasts')
    ap.add_argument('--no-console', action='store_true', help='no admin console on stdin (services, Docker)')
    ap.add_argument('--plugins', action='append', default=[], metavar='DIR', help='folder of server plugins (.py); can be repeated. Always loaded: ./plugins and <data>/plugins')
    ap.add_argument('--admin-port', type=int, default=adminpanel.DEFAULT_PORT, help='port of the web admin panel (default %(default)s)')
    ap.add_argument('--admin-bind', default='127.0.0.1', help='who can open the admin panel (default: this PC only; 0.0.0.0 = every interface)')
    ap.add_argument('--admin-password', help='set the password of the admin panel (8 characters at least)')
    ap.add_argument('--no-admin', action='store_true', help='no web admin panel')
    ap.add_argument('--debug', action='store_true', help='log every message')
    a = ap.parse_args(argv)

    log = adminpanel.RingLog(lambda *x: print(time.strftime('%H:%M:%S'), *x, flush=True))
    os.makedirs(a.data, exist_ok=True)
    hub = mpserver.Hub(a.data, host=a.host_name, port=a.port or mpnet.DEFAULT_PORT, log=log, debug=a.debug)
    import fkplugins
    folders = list(a.plugins) + [os.path.join(os.getcwd(), 'plugins'), os.path.join(a.data, 'plugins')]
    seen = []
    for d in folders:
        d = os.path.abspath(d)
        if d not in seen: seen.append(d)
    fkplugins.load_plugins(hub, seen, os.path.join(a.data, 'plugin_data'))
    cfg = mpnet.ServerConfig(os.path.join(a.data, 'server.json'))
    for k, v in (('port', a.port), ('name', a.name), ('motd', a.motd), ('password', a.password), ('max_players', a.max_players)):
        if v is not None: cfg[k] = v
    if a.no_discovery: cfg['lan_discovery'] = False
    adminpanel.apply_tuning(hub, cfg)
    try: net = ArkServer(hub, cfg, log=log, bind=a.bind).start()
    except OSError as e:
        print('Cannot listen on %s:%s - %s' % (a.bind, cfg['port'], e), file=sys.stderr)
        return 1
    hub.port = net.port
    i = net.info()
    print('FunkeyServer "%s" is running.' % i['name'], flush=True)
    print('  Listening on port %d   Max players: %d   Data: %s' % (net.port, i['max'], os.path.abspath(a.data)), flush=True)
    print('  Reach it at: ' + '   '.join('%s:%d' % (ip, net.port) for ip in mpnet.local_ips()), flush=True)

    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try: signal.signal(sig, lambda *_: stop.set())
        except (ValueError, OSError): pass
    panel = None
    if not a.no_admin:
        panel = adminpanel.Panel(hub, net, log, a.admin_bind, a.admin_port, on_stop=stop.set)
        try:
            if a.admin_password: panel.set_password(a.admin_password)
            first = panel.first_password(); panel.start()
            here = '127.0.0.1' if a.admin_bind in ('127.0.0.1', '0.0.0.0', '::', '::1') else a.admin_bind
            print('  Admin panel: http://%s:%d' % (here, panel.port), flush=True)
            if first: print('  Admin password: %s   (shown only once; --admin-password sets another one)' % first, flush=True)
        except adminpanel.Problem as e: print('--admin-password: %s' % e, file=sys.stderr); net.stop(); return 1
        except OSError as e: print('  Admin panel not started: port %d - %s' % (a.admin_port, e), file=sys.stderr, flush=True); panel = None
    if not a.no_console and sys.stdin and sys.stdin.isatty():
        def console():
            print('Admin console: type "help" (list, kick, ban, ... stop).', flush=True)
            try:
                for line in sys.stdin:
                    if not line.strip(): continue
                    r = net.command(line)
                    if r == 'STOP': stop.set(); break
                    print(r, flush=True)
            except (EOFError, OSError): pass
        threading.Thread(target=console, daemon=True).start()
    while not stop.is_set(): stop.wait(0.5)
    if panel: panel.stop()
    net.stop(); print('Server stopped.', flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
