# FunkeyServer

A small, standalone **local server for U.B. Funkeys** (the *Arkone* protocol). Pure Python 3.10+, **no dependency**, no database, no game files needed.

It is the server of [FunkeyReborn](https://github.com/FunkeyReborn/FunkeyReborn), cut out so that any other project can use it: a launcher, a web build, a fan client, or the original game redirected to your own machine.

## Tested together

One FunkeyServer with three games at once, on a Windows PC (December 2026): OpenFK (real Flash Player), OpenFK patched with FunkeyReborn (`py core/build.py <game folder>`) and FunkeyReborn (Ruffle).

| | OpenFK | OpenFK patched with FunkeyReborn | FunkeyReborn |
|---|---|---|---|
| Accounts, friends, private messages | yes | yes | yes |
| Crib invitations | yes, with a house phone bought in a shop | yes | yes |
| Gifts of the admin panel | no | yes | yes |
| See each other in the worlds | no | yes | yes |
| Newest chat message shown at once | no | yes | yes |

An invitation: from your crib, with a house phone placed in it, select a friend who is online and not busy, then press the phone button.

## Write your own server

The whole protocol of the game is documented in **[docs/PROTOCOL.md](docs/PROTOCOL.md)**: framing, login, friends, chat and cribs, cloud save, Angus' Lab, the eight multiplayer games, shared levels, the traps we fell into and what is still missing. If your own server is stuck somewhere, start there.

## What it does

| Plugin | What works |
|---|---|
| 0 Core | guest login, account login, service/plugin details |
| 1 Users | accounts with a unique Funkey name, friends, private messages, phone/chat status, invitations, online/offline notices, `FunkeyBot` (always-online friend) |
| 2 Chat | shared lobbies, crib visits, presence, messages, special events, world sync, host kick |
| 7 Galaxy | cloud save of the profile (`lpv vsu spp sp lp`), leaderboard stats (`gls`) |
| 13 Gifts | what the admin gives: coins, coconuts, items, familiars, a message (needs a FunkeyReborn game) |
| 14 World presence | players see each other in the worlds (needs a FunkeyReborn game) |
| 10 Trunk | Angus' Lab shop: familiars, jammers, moods, cleaning stations, 491 items, transactions. Free, unless fair play is on |
| 3 4 5 6 8 9 11 12 Games | the eight multiplayer games, between two players (random opponent or invited friend): Rock 'Em Sock 'Em Sprocket, Jongg Challenge, Rainbow Shootout, Bombastic Billiards, Funkey Fighters, Sushi Showdown, Rasteroids, Lillytadd Tiles (also against FunkeyBot) |

Not implemented: the HTTP "galaxy" side (postcards, update files). The other 41 games are single-player. Details in [docs/PROTOCOL.md](docs/PROTOCOL.md).

Accounts are stored with salted PBKDF2 hashes (`data/users.json`); profiles are plain files in `data/profiles/<name>/`.

## Run it

```
py funkeyserver.py          # Windows
python3 funkeyserver.py     # Linux / macOS
```

Or `Start_Server.bat` / `./start_server.sh`. The data folder (`./data`) is created on the first run, with `server.json`.

```
--port 80            TCP port (default 7777; the original game uses 80)
--bind 127.0.0.1     only this PC (default: every interface)
--name / --motd      what the server list shows
--password PW        password asked from FunkeyReborn launchers
--max-players N      player limit (default 8)
--data DIR           where accounts and profiles live
--no-console         no admin console (service, Docker)
--admin-port N       port of the web admin panel (default 7780)
--admin-bind ADDR    who can open the panel (default 127.0.0.1: this PC only)
--admin-password PW  set the password of the panel (8 characters at least)
--no-admin           no web panel
--plugins DIR        folder of server plugins (repeatable; ./plugins and <data>/plugins are always loaded)
--debug              log every message
```

Admin console (type in the terminal): `list`, `kick`, `ban <name|ip>`, `unban`, `banlist`, `motd`, `name`, `password`, `max`, `guests on|off`, `whitelist on|off|add|remove|list`, `levels`, `dellevel <number>`, `info`, `stop`. All settings are also in `data/server.json`.

## No cheating (off by default)

For servers where coins must be earned: `fairplay on` in the console, or the box in Settings of the admin panel. It is done by the server alone, the games are not changed.

The game saves its profile on the server and loads the server's copy when that one is newer. A save that adds more than the limits (`fair_coins` 5000, `fair_coconuts` 200, `fair_items` 20 in `data/server.json`, plus what the admin gave) is refused: the player gets the last good save back at the next login, and the log says who and what. A first save that is already rich starts from the money of a new player. Angus' Lab keeps its prices (familiar 100, item 100, mood 100, cleaning station 100, jammer 10 each) and its money is earned by playing: 1 for every 10 coins gained in accepted saves (`fair_loot_rate`). It is credited when the game saves on the server.

What it cannot do:

* check a client that never saves on the server: **FunkeyReborn keeps its save on its PC**, so this covers OpenFK and the original game
* stop small cheats that stay under the limits
* a player who refuses to load the server copy keeps his own on his PC, but it is never saved on the server again

Turn guests off too: a guest has no save to check.

## Games made by the players

The game makers of Ace and Mulch can share games again: the server keeps them in `data/levels`, with their picture, number of plays and stars (top, latest, random, search). A game belongs to an account, or, without an account, to the launcher that shared it. 10 games per player in each maker. Players need FunkeyReborn; `levels.py` is the same file as in FunkeyReborn. Remove a game with the panel (Shared games) or `dellevel <number>`: its author keeps his copy.

## Admin panel

Open `http://127.0.0.1:7780` while the server runs. The panel is in English, with French, Spanish and German in the menu at the top right. The password is printed in the server window at the first start, once; `--admin-password` sets another one.

* **Players**: who is online and what they play; kick, ban the name or the address
* **Give**: coins, coconuts, items (by number) and familiars, with a message. An account that is not connected gets it the next time. The player needs a recent FunkeyReborn
* **Accounts**: new password, delete
* **Bans and access**: banned names and addresses, allowed names
* **Games**: turn times, lives, health, rounds of the eight games. The original server is gone, so our defaults are guesses: tune them here
* **Settings**: name, message of the day, player limit, password to join, guests, whitelist, stop
* **Log**: the last lines

Only the PC of the server can open it. `--admin-bind 0.0.0.0` opens it to your network, but it is plain HTTP: do not open this port on the internet, use a VPN or an SSH tunnel (`ssh -L 7780:127.0.0.1:7780 you@server`).

## Docker

```
docker build -t funkeyserver .
docker run -p 7777:7777 -p 127.0.0.1:7780:7780 -v $PWD/data:/data funkeyserver
```

The panel password is in `docker logs`. Keep the `127.0.0.1:` in front of 7780.

## Plugins

Drop a Python file in `plugins/` and restart: it can answer its own messages (scoreboards, gifts, mini-games…). A mod talks to it with `ModAPI.net` from the [SDK](https://github.com/FunkeyReborn/SDK). See [docs/PLUGINS.md](docs/PLUGINS.md) and `examples/plugins/`.

## One port, three kinds of client

The first bytes of a connection decide how it is handled, so you open a single port:

* **Raw Arkone**: the game's XMLSocket, XML messages ended by a NUL byte. A client message looks like `<tag .../>SID|BID|PID|#`; answers are plain XML + NUL, plugin answers are wrapped as `<h{PID}_{BID}>...</h...>`. `<policy-file-request/>` is answered.
* **WebSocket** (`ws://host:port/ws`): the same stream in binary frames, for Ruffle or any browser build.
* **FKR1**: the FunkeyReborn launcher's handshake (password, player limit, server list, LAN discovery on UDP 7778).

Raw and WebSocket clients have no password step, the game's own account login is the only gate. Bans, whitelist, guest switch and player limit apply to all three.

## Using it with the original game

The original game reads the server address from its own `config.rdf` (keys `arkone_host` and `arkone_port`, `a1.mattel.com` port 80 by default), so there is no need to touch the system hosts file: set those two values to your server. OpenFK users can also set the address in the OpenFK configuration.

`config.rdf` is encoded and cannot be edited as plain text; `decode()` and `encode()` in [`core/rdf.py`](https://github.com/FunkeyReborn/FunkeyReborn/blob/main/core/rdf.py) convert it both ways. Keep a copy of the original file. If you keep port 80, run `funkeyserver.py --port 80` (administrator / root).

OpenFK, with the real Flash Player, has been tested on this server, and so has the WebSocket path of FunkeyReborn (Ruffle). The original 2007 launcher with a re-encoded `config.rdf` has not been tried.

## Tests

```
py tests/test_protocol.py      # protocol, accounts, chat, trunk, bans (throw-away server)
py tests/test_standalone.py    # starts funkeyserver.py and talks raw / WebSocket / FKR1
py tests/test_plugins.py       # server plugins: loading, isolation, storage
py tests/test_levels.py        # the shared games
py tests/test_admin.py         # the web admin panel
py tests/test_games.py         # the eight games
py tests/test_world.py         # players in the worlds
```

## Credits and license

MIT, see [LICENSE](LICENSE). The protocol was worked out from the game's own files and from the community servers [Terra](https://github.com/kleineluka/terra) (kleineluka), [A1Emu](https://github.com/GittyMac/A1Emu) (GittyMac, Lako) and [UBFunkeysServer](https://github.com/Lautha1/UBFunkeysServer) (Lautha1); the code here is written again. U.B. Funkeys is a trademark of Mattel / Radica; this is a fan preservation project and ships no game files.
