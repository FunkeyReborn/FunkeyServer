# The U.B. Funkeys server protocol ("Arkone")

What a server needs to answer the original game, so that anybody can write or finish one, in any language.

It was worked out from the game's own code and from the work of the community (see [Credits](#credits)), and written again in our own words.
The reference implementation is this repository; each section names its file.

**How much to trust each line**

* Unmarked: implemented in this server.
* **(client)**: read in the game's code, *not* implemented or not verified here. A good place to contribute.
* **(ours)**: added by FunkeyReborn. The original game never sends it.

## Contents

1. [Connection and framing](#1-connection-and-framing)
2. [First session, step by step](#2-first-session-step-by-step)
3. [Service messages `a_`](#3-service-messages-a_)
4. [Users and friends `u_` (plugin 1)](#4-users-and-friends-u_-plugin-1)
5. [Chat, cribs and world sync (plugin 2)](#5-chat-cribs-and-world-sync-plugin-2)
6. [Profile save, "Galaxy" (plugin 7)](#6-profile-save-galaxy-plugin-7)
7. [Angus' Lab, "Trunk" (plugin 10)](#7-angus-lab-trunk-plugin-10)
8. [Multiplayer games](#8-multiplayer-games)
9. [Games made by the players (web service)](#9-games-made-by-the-players-web-service)
10. [Additions of FunkeyReborn](#10-additions-of-funkeyreborn)
11. [Pitfalls](#11-pitfalls)
12. [What is still missing](#12-what-is-still-missing)

## 1. Connection and framing

The game opens a Flash `XMLSocket` (plain TCP). The original game uses port **80**; this server defaults to 7777.
The address comes from the game's configuration (`config.rdf`, or the OpenFK settings).

* Every message, both ways, is one XML element followed by a **NUL byte** (`\0`).
* The real Flash Player first sends `<policy-file-request/>\0`. Answer with a cross-domain policy followed by `\0`:

```xml
<?xml version="1.0"?><cross-domain-policy><allow-access-from domain="*" to-ports="*"/></cross-domain-policy>
```

### Client to server

Messages sent by a plugin carry a routing suffix **after** the XML:

```
<ms m="hello" t="..." id="..."/>SID|PID|PID|BID#
```

| Part | Meaning |
|---|---|
| `SID` | service id, the `s` you gave at login (this server uses `1`) |
| `PID` | plugin id, written twice |
| `BID` | board id: which game room (`0` when there is none) |

The service messages `a_...` have no suffix. Cut the message at its last `>`: what follows is the route.

### Server to client

No suffix. The client picks the receiver from the **root element name**:

| Root | Goes to |
|---|---|
| `a_...` | the application (login, service details) |
| `u_...` | the user plugin |
| `h<PID>_<BID>` | the plugin `PID` on board `BID`. **Its children are the messages** (there can be several) |

```xml
<a_lru r="0" u="1001" n="Max" p="..." s="1"/>
<h2_0><jn r="0" id="lobby_1"/></h2_0>
```

### Plugin ids

| PID | Plugin |
|---|---|
| 0 | core |
| 1 | users |
| 2 | chat |
| 3 | Rock 'Em Sock 'Em Sprocket (boxing) |
| 4 | Jongg Challenge (mahjong) |
| 5 | Rainbow Shootout (soccer) |
| 6 | Bombastic Billiards (pool) |
| 7 | galaxy (profile save) |
| 8 | Funkey Fighters |
| 9 | Sushi Showdown (Chinese checkers) |
| 10 | trunk (Angus' Lab) |
| 11 | Rasteroids |
| 12 | Lillytadd Tiles (dominoes) |
| 13, 14 | **(ours)** gifts, world presence |

### Keep-alive

The client may send `<p/>` (with or without routing). This server answers `<p t="30"/>`.
**(client)** A plugin starts its own periodic `<p/>` when it receives a `p` with `t` (seconds) addressed to it, that is, wrapped in `h<PID>_<BID>`.

## 2. First session, step by step

```
C: <a_gpd p="1"/>                                  what serves plugin 1?
S: <a_gpd s="1" xi="host" xp="80" bi="host" bp="80" p="1"/>
C: <a_lru n="Max" p="secret" l="1"/>
S: <a_lru r="0" u="1001" n="Max" p="secret" s="1"/>
C: <u_gbl/>SID|1|1|0#
S: <u_gbl r="0"><buddy id="1000" n="FunkeyBot" s="0" o="1" ph="0"/></u_gbl>
```

The `a_gpd` questions can come at any time, one per plugin the client creates. Answering all of them with your own host and port and `s="1"` keeps everything on one connection.

## 3. Service messages `a_`

`mpserver.py`

| Client | Server | Notes |
|---|---|---|
| `a_lru n p l="1"` | `a_lru r u n p s` | login |
| `a_lgu c a d` | `a_lgu r u n p s` | guest login |
| `a_gsd s` | `a_gsd s xi xp bi bp` | details of service `s`. `xi`/`xp` = XML host/port, `bi`/`bp` = binary host/port |
| `a_gpd p` | `a_gpd s xi xp bi bp p` | which service runs plugin `p` |
| `a_gsl` | `a_gsl r="0"` | service list. **(client)** each child holds `id xi xp bi bp` |
| `a_gfl c` | `a_gfl r="0"` | file list. **(client)** `url` attribute, then children `n p t d o c` (name, plugin, type, show at once, pop-up, closable) |
| | `a_alo` | **(client)** "you are logged in somewhere else" |

`r` of a login, as this server uses it: `0` ok, `1` already online (or guests refused), `4` wrong password, `5` unknown or refused name. **(client)** the game also has branches for `2` and `3`.

**Guests reconnecting.** After a guest login the game treats the guest as a player: if the connection drops, it logs in again with `a_lru n="Guest3" p=""`. Treat that as a guest login, not as an unknown account.

## 4. Users and friends `u_` (plugin 1)

`mpserver.py`. Ids are numbers. `FunkeyBot` (id 1000) is a friend this server adds to every list.

| Client | Server | Notes |
|---|---|---|
| `u_reg l p c a d [e sq sa av cs cm fn ln t b g]` | `u_reg r [u]` | register. `l` name, `p` password, `sq`/`sa` secret question and answer (`a` is an affiliate id, not the answer), `av` avatar, `fn`/`ln` first and last name. `r`: `0` ok, `1` name taken, `2` bad name |
| `u_gbl` | `u_gbl r="0"` with `<buddy id n s o ph/>` children | friend list. `s` chat status, `o` online 0/1, `ph` phone status |
| `u_abd b` or `n` | `u_abd r b n o s ph` | add a friend by id or name. Send it to **both** players. Include `o`, or the new friend looks offline |
| `u_abr b or n, r, [a]` | | answer to a friend request (`r`), with a reason. This server adds friends at once and ignores it |
| `u_dbd b` | `u_dbd r="0" b` | delete a friend |
| `u_dbr b n r` | | answer to a removal request, ignored |
| `u_fbd b bf cf` | `u_fbd r="0" b` | change the flags of a friend |
| `u_ccs s` | `u_ccs s id` to the sender, same to the friends | chat status |
| `u_cph ph` | `u_cph ph id` to the sender, `u_cph u ph` to the friends | phone status. **The friend's id is read from `u`** |
| | `u_cos id o` | a friend went online (`o="1"`) or offline (`o="0"`) |
| `u_spm f t m` | `u_spm r="0" f t m` | private message: echo to the sender (acknowledgement) and deliver to `t` |
| `u_gup`, `u_gsp` | `u_gup r id l [av cs cm fn ln t b g]` | own profile |
| `u_sup ...` | `u_sup r` | update the profile (same attributes as `u_reg`) |
| `u_gsq l` | `u_gsq r sq` | secret question |
| `u_acp l o p` | `u_acp r` | change password: `o` old, `p` new |
| `u_afp l` | `u_afp r="1"` | forgotten password (would need e-mail) |
| `u_gfl c` | `u_gfl r="0"` | |
| `u_gul` | `u_gul r` | **(client)** named "get USA states list" in the game. This server also answers `u_gul l` as a name lookup (`r id n`) |
| `u_gcl`, `u_gwl`, `u_gus`, `u_gcb` | | **(client)** currency list, country list, user statistics, balance. Not implemented |

No screen of the game sends the password and profile commands; a mod can.

### Invitations

```
A -> S : <u_inv f="A" t="B" p="PID" bid="ROOM" gid="GAME" av="FUNKEY"/>
S -> B : the same element, with f set by the server
B -> S : <u_inr f="A" t="B" a="1" p="PID" bid="ROOM" .../>
S -> A : the same element
```

`f` is always the one who **invites** and `t` the one invited, in the question and in the answer. If B is not online, answer A yourself with `u_inr a="2"`.

| `a` | Meaning |
|---|---|
| 0 | declined |
| 1 | accepted |
| 2 | busy |
| 3 | play later |
| 4 | does not want to play |

A crib invitation uses the same two messages. The game offers it from your own crib, with a house phone in it, for a friend who is online and free.

## 5. Chat, cribs and world sync (plugin 2)

`chat.py`. Rooms: `lobby_<type>` is shared by everybody who asks for that type; `crib_<uid>` belongs to player `uid` and closes when he leaves.

A player is described by `<pr n="name" uid="id" f="funkey id" dl="outfit data"/>`.

| Client | Server | Notes |
|---|---|---|
| `jn t [id]` + `<pr/>` | `jn r id` | join. `r="1"`: that crib is closed or full (6 guests) |
| `cr t` + `<pr/>` | `cr mx="6" id="crib_<uid>"` | create your crib room |
| `lv t id` | to the others: `pd id` | leave |
| (disconnect) | to the others: `of id` | |
| (host left) | to the guests: `cd id` | the crib closes |
| `ms m t id` | `ms n m` to **everybody**, sender included | chat line. `n` is the sender's name |
| `cp t id` + `<pr/>` | `cp` with the `<pr/>` | change of Funkey or outfit |
| `ko t id u` | `ko id` to the player kicked, `pd` to the others | host only |
| `se t id` + children | the same `se`, to the others | game events, below |

**After a successful `jn`**, send: `jn`, then `<pj>` with one `<pr/>` per player in the room, then `<cp>` with the same list, then one `<on id/>` per other player.
To the players already there: `<pj>`, `<cp>`, `<on id/>` for the newcomer.

### Events inside `<se>`

The server does not need to understand them: relay the whole element unchanged.

| Child | Attributes | Meaning |
|---|---|---|
| `pl` (one per screen) | `id` player, `s` screen, `n="x:y"` node, `a` visible 0/1 | where I am |
| `mv` | `id` player, `s` screen, `n="x:y"` | walk to a node |
| `od` | `id` player, `f` from, `t` to | open a door |
| `ia` | `id` player, `s` screen, `o` item order | use an item |
| `pi` | `id` **item**, `x y`, `o` order, `s` scale, `sid` screen | the host places an item |
| `ri` | `s` screen, `o` order | the host removes an item |
| `cr` | `id` host, child: the crib XML | layout of the crib, for visitors |

The original game shares positions only inside a crib or a chat room, never in the open world.

## 6. Profile save, "Galaxy" (plugin 7)

`mpserver.py`. The whole save of a player is one `<profile ...>` XML. Its `sid` attribute counts the saves.

| Client | Server | Notes |
|---|---|---|
| `lpv` | `<lpv v="12"/>` or `<lpv/>` | version of the server's copy |
| `vsu` | `<vsu id="0"/>` | version of the statistics |
| `sp c="3"` | `<rr/>` | "I will send 3 parts" |
| `spp n="3" v="..."` | `<rr/>`, after the last part `<sp v="13"/>` | one part |
| `lp` | the `<profile>` element | load |
| `gls id` | `<gls id><records id><record .../></records></gls>` | leaderboard. `1`: games played (`record id sp`), `2`: loot (`record id c`) |
| | `<sp/>` or `<ge/>` | failure **(client: `ge` = galaxy error)** |

All answers are wrapped in `<h7_0>...</h7_0>`.

**Saving, precisely**

1. The client cuts the profile into parts numbered 1 to N and sends the **last part first**. So **prepend** each part to what you have.
2. The text of a part is escaped. Join all parts, then unescape the whole.
3. Read the attributes of `spp` by name: they are not always in the same order.
4. Read `sid` in the profile, store it with `sid + 1`, answer `<sp v="sid + 1"/>`.

**Loading.** At login the game asks `lpv`. If the server's version is higher than the local one, it loads the server's copy (and asks first when the local save is not new). This is what makes a server-side anti-cheat possible: `fairplay.py` refuses a save by keeping the last good copy with a higher `sid`.

## 7. Angus' Lab, "Trunk" (plugin 10)

`trunk.py`, ids in `trunk_catalog.json`. Answers are wrapped in `<h10_0>...</h10_0>`. The money of this shop ("loot") was sold by Mattel; here it is free, or earned by playing when fair play is on.

| Client | Server | Notes |
|---|---|---|
| `glb` | `<glb b="99999"/>` | balance |
| `gfl` | `<gfl>` + `<f rid id c dc h d/>` | familiars: `rid` catalog id, `id` sale number, `c` price, `dc` price with the matching Funkey, `h` hours |
| `gjl` | `<gjl>` + `<j rid id c q d/>` | jammer packs: `q` quantity |
| `gml` | `<gml>` + `<m rid id c q d/>` | moods |
| `gcl` | `<gcl>` + `<c rid id c q d/>` | cleaning stations |
| `gil` | `<gil>` + `<i rid id c q d/>` | items |
| `grl` | `<grl/>` | crib rooms (empty here: the game would need their room data) |
| `gsl` | `<gsl/>` | specials: same elements as above, mixed |
| `gua` | `<gua>` + `<f id p c/>`, `<j id p c/>`, `<m id/>` | what the player owns. Familiar: `p` start, `c` time left. Jammers: `p` used, `c` total |
| `gutc` | `<gutc c/>` | number of transactions |
| `gut f t` | `<gut>` + `<t id rid d c b/>` | transactions from `f` to `t`: date, cost, balance after |
| `asp id p` | `<asp/>` | stores a value of an asset (familiar start, jammers used) |
| `bf` `bj` `bm` `bc` `bi` `br` + `id` | same name, `id b` | buy a familiar, jammers, mood, cleaning station, item, room. `id` = sale number, `b` = new balance |
| | `te` | **(client)** transaction error |

The client gives the thing to the player **as soon as** it reads the answer to a purchase. To refuse one, do not send that answer (this server sends `glb` instead).

## 8. Multiplayer games

`mpgames.py`. Every game message goes in `<h<PID>_<room>>...</h...>`; `<room>` is the number you gave as `bid`.

### Common to the eight games

| Client | Server | Notes |
|---|---|---|
| `jn pr c="0"` | `jn r="0" bid` | random opponent: join a waiting room or open one |
| `jn pr c="1"` | `jn r="0" bid` | open a private room, then invite with `u_inv` |
| `jn pr bid` | `jn r bid` | accept an invitation. `r="1"`: room gone |
| | `oj n pr` to both | opponent found: each client loads the game screen |
| `rp` | | "loaded" or "ready for the next round". Start when **both** said it |
| | `sg ...` | start |
| `ms m` | `ms n m` to both | chat bubble |
| `pa` | `pa` to both, once **both** asked | play again |
| `lv` | to the other: `go r="5" a="0" s="0"` during a game, `lv r="1"` outside | leave |
| (disconnect) | `go r="4"` or `lv r="0"` | |
| `fp` | `fp p="games/"` | file path |
| `rs` | the other wins | resign |
| `dw` `dr` | relayed | draw offer and answer |
| | `go r a="1" s="0"` | result |

The first answer to `jn` goes on the board the client used (usually `0`); everything after goes on the room's board.

Result codes `r` of `go`, seen by the player who receives it: `0` win, `1` lose, `2` draw, `4` opponent lost the connection, `5` opponent left, `7` opponent idle (win), `9` idle (loss).

The player who starts alternates from one game to the next.

### Rock 'Em Sock 'Em Sprocket (3)

200 health, 3 lives. `e` = action (`3` to `8` are blows), `h` = damage.

| Client | Server |
|---|---|
| `pe e h` | `oe e h` to the opponent (`h` = health **he** has left) |

Server only: `pr p k d z` (delays), `nr pl ol ph oh` (round: my lives, his, my health, his), `pe e` (forced action on yourself; `10` = knocked out), `ps s` / `os s` (my score, his).

At the start: `pr`, `nr`, `sg t="0"`. A robot can only be hit after it has moved once, so this server then makes both dodge (`oe e="1"`).

### Jongg Challenge (4)

166 tiles, 20 s per turn, 3 lives.

* `ts s="..."`: the tiles, **before** `rp`. Five letters per tile: x, y, layer, suit, value, with `A` = 0, sorted by layer.
* Suits: 1 numbers, 2 circles, 3 bamboos, 4 winds, 5 dragons, 6 flowers, 7 seasons, 8 +200, 9 +400, 10 +25 % time, 11 +75 % time, 12 wand, 13 freeze, 14 shuffle.
* A tile is free when nothing is on it and one of its left or right sides is open. Flowers and seasons match by suit, others by suit and value.

| Client | Server |
|---|---|
| `tr` with one or two `<t x y z/>` (one only for freeze and shuffle) | `tr` with the same tiles, to both |

Server only: `sg t="3000"`, `pt t` (your turn) / `ot t` (his turn), `pi s l` / `oi s l` (my points and lives, his), `fr t` (freeze, milliseconds), `ts` again after a shuffle, `nm` (no more matches: the best score wins). A turn without any pair costs a life.

### Rainbow Shootout (5)

Penalty shoot-out, 5 shots each. No `sg` in this game.

* `cc c`: role, `1` kicker, `2` keeper, sent **before** `rp`, and again when the roles swap.
* `nr`: next shot.

| Client | Relayed to the opponent |
|---|---|
| `cm d x` (keeper moves) | `cm d x` |
| `sp x y z p` (kicker shoots) | `sp x y z p` |
| `bs c m lx d` (keeper's game reports the outcome) | `bs c m lx d`; `c="2"` is a goal |

Then `ps s` / `os s`.

### Bombastic Billiards (6)

8-ball, 60 s per turn. **Both clients simulate the same shot**; the shooter reports the result. Balls: `1` cue, `2`-`8` one group, `9` the eight ball, `10`-`16` the other group.

| Client | Server |
|---|---|
| `cs ...` (cue), `sp ...` (shot), `pc ...` (pocket) | relayed unchanged to the opponent |
| `er s p` with `<b i s x/>` children | end of shot, both clients send it. `s="1"` on `er` = foul, `p` = pocket check for the eight ball. On a ball: `i` number, `s="1"` pocketed, `x` order in the tray |

Server: `sg t`, `nt u="user id"` (whose turn), `ps s` / `os s`. The server judges groups, turns and the eight ball.

### Funkey Fighters (8)

100 health, 2 rounds to win, 99 s per round. `jn` also answers `p` (player 1 or 2). **This game never sends `rp`**: `rtt` means ready.

| Client | Server |
|---|---|
| `ping` | `ping` to the sender |
| `rtt` | when both said it: `rd d="99"` |
| `_mv _st _jm _pu _ki _hb _ep _jk _sa _ht _sr _scr bl ul` | relayed unchanged |
| `_hr v` | damage **my own** character took: subtract it, relay it |

End of a round: `ro p t` (`p` winner 1 or 2; `t`: `0` KO, `1` time up).

### Sushi Showdown (9)

Chinese checkers, 20 s per turn, 3 missed turns lose. `jn` also answers `plyrs="2"` and `pi` (player 0 or 1). Each player sees the board from his own side; a player has won when all ten pieces have `y <= 3`.

| Client | Server |
|---|---|
| `mv pi x y` (piece 0-9) | `mv p pi x y` to both |
| `rt` (move shown) | when both said it: next turn |

Server: `sg t="20000"`, `nt p` (whose turn).

### Rasteroids (11)

60 s per turn, 4 levels.

| Client | Server |
|---|---|
| `fs` `jmp` `mv` `ws` (from the player whose turn it is) | relayed unchanged |
| `dc` (shot over) | when both said it: next turn |
| `ro go gor` | end of a level (`go="1"`) or of the game (`go="0"`) |

Server: `sg t="60000" p="0"`, `nr l c` (level; `c="1"` for player 0), `tc t p` (`t="1"`: your turn, `p` milliseconds).
**This game swaps the codes `0` and `1` in `go`.**

### Lillytadd Tiles (12)

Double-six dominoes, 3 rounds, 30 s per turn. Tile ids are the index in (0,0), (0,1) ... (6,6). The clients count the points; the server deals.

| Client | Server |
|---|---|
| `mv b s` (tile, `s="1"` = left end) | `mv b s p` to both (`p` user id) |
| `rt` (move shown) | when both said it: next turn |
| `rp` between rounds | next deal |

Server: `sg p="user id" t="30"` and `sd b="3,7,..."` (your hand), `nt p`, `nb b="..."` (tiles you drew), `br n` (number your opponent drew), `ed o="..."` (end of a round, the opponent's remaining tiles). After the third round: `go`.

## 9. Games made by the players (web service)

`levels.py`. The level editors (Ace and Mulch) do **not** use the socket. The game hands the request to the program that runs it (the wrapper, through `fscommand("SendMsg", ...)`):

```xml
<netcommands installationid="..." userid="..." name="..." pass="..." h="1" confirm="1">
  <save_level gn="BOMBER" id="0" n="MyLevel" uid="1001" tnurl="..."><level_data>...</level_data></save_level>
</netcommands>
```

The wrapper sends the answer back to the game inside `<netcommands>`, as an element of the **same name** with `r` (`0` ok; otherwise the text `ugg_error_<r>` of the game). Never trust the `name`, `pass` or `uid` of the request: take the owner from the logged-in session.

| Request | Attributes | Answer |
|---|---|---|
| `add_level` | `gn n` | is this name free? `r="3"` = taken |
| `save_level` | `gn id n uid tnurl` + `<level_data>` | `id ver lcnt`. `id="0"` = new |
| `del_level` | `id` | |
| `get_level` | `id` | the `<level_data>` |
| `get_level_info` | `id tnpath save` | one `<level id n un ver v r tnurl/>` (`un` author, `v` plays, `r` stars) |
| `end_level` | `id uid rat end` | `rat` 1-5 stars, `end` finished or left |
| `get_coins` | `gn uid` | `c`: coins earned by the author since last time |
| `get_sh_levels` | `gn tnpath save uid` | the player's own shared levels |
| `get_top` | `gn t c` | `t`: `b` best, `l` latest, `r` random |
| `search` | `gn w t ps pn` | `t`: `k` keyword, `a` author, `g` name; page size and number |
| `load_tn` | `n tnurl tnpath` | make the picture available locally |

Error numbers used here: `1` not allowed, `2` bad request, `3` name taken, `4` not found, `6` failed, `7` too many (10 per player and game).

**(client)** Other `netcommands` of the game, not implemented: `registercrib`, `savecrib`, `loadcrib`, `postcard`, statistics, `ping`.

## 10. Additions of FunkeyReborn

The original game ignores these, and a server without them works.

**World presence (14)**, `world.py`: `<wp z="zone" x y f="funkey id"/>` (I am here), `<wl/>` (I left). The server tells the players of the same zone: `<h14_0><wpm id n x y z f/></h14_0>` and `<wpx id/>`.

**Gifts (13)**, `gifts.py`: client `<gvhi/>` (I can receive), server `<h13_0><gv id c n i all f t/></h13_0>`, client `<gvok id/>` (received and saved).

**Join handshake**, `mpnet.py`: the FunkeyReborn launcher first sends one line `FKR1 {json}\n` (password, server list), then the normal stream. Not needed for the original game.

## 11. Pitfalls

Things to watch for:

* The routing is `SID|PID|PID|BID#`. The plugin id is the third field.
* Attribute order is not the order in the code. Read attributes **by name**.
* The game can send XML that a strict parser refuses: two attributes with no space between them (`dx="1"extP="2"`).
* Some game messages reuse the name of a system one (`sp` is a save **and** a shot). Look at the plugin id first.
* Send the friend list with `o` set, and `o` again in `u_abd`, or friends look offline.
* In `u_cph` to a friend, his id goes in `u`, not `id`.
* Chat messages must be sent back to the sender too.
* A guest logs in again with `a_lru` and an empty password.
* The phone button of a crib needs `phone="1"` in the profile. The game sets it when a house phone is bought in a shop.

## 12. What is still missing

* The HTTP side of the original service: postcards, online cribs (`registercrib`, `savecrib`, `loadcrib`), statistics, update files.
* The messages marked **(client)** above.
* Secret question recovery by e-mail.

If you find how one of these works, a pull request on this file is welcome.

## Credits

* The game: U.B. Funkeys by Radica / Mattel. This project is not affiliated with them, and contains none of their files.
* Community servers that opened the way: **Terra** by kleineluka and **A1Emu** by GittyMac.
* **bluisblu**'s [XmlMessageDoc](https://github.com/bluisblu/XmlMessageDoc) helped confirm several game messages.
* [OpenFK](https://github.com/GittyMac/OpenFK), the open-source launcher of the original game.

You may use this document to write your own server, in any language. It is under the [MIT license](../LICENSE) of this repository.
