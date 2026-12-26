# Protocol notes (Arkone)

Stream: XML messages, each ended by a NUL byte (`\0`).

* Client -> server: `<tag attr="..."/>SID|BID|PID|#`  (the routing part follows the XML; `PID` is the plugin, `BID` the board/game id). Core/user messages have no routing.
* Server -> client: plain `<tag .../>`; plugin answers are `<h{PID}_{BID}><tag .../></h{PID}_{BID}>`.

## Core (0) and Users (1)

`a_lgu` guest login · `a_lru n p` login (r: 0 ok, 1 already online, 4 bad password, 5 unknown / refused) · `a_gsd a_gpd a_gsl a_gfl` service info ·
`u_reg l p sq a` register (r: 0 ok, 1 name taken, 2 bad name) · `u_gbl` buddy list · `u_ccs s` chat status · `u_cph ph` phone status · `u_abd` / `u_dbd` add / delete friend ·
`u_spm t m` private message · `u_inv` / `u_inr` invitation and answer · `u_gul l` look a name up · `p` ping.

## Galaxy (7)

`lpv` profile version · `vsu` · `spp` / `sp` save the profile (whole or in parts, `sid` counts the saves) · `lp` load · `gls id` leaderboard (1 games played, 2 loot).

## Trunk (10)

`gua glb gfl gjl gml gcl gil grl gsl gutc gut asp bf bj bm bc bi br`. Catalog in `trunk_catalog.json`; balance is fixed (buying never costs).

## Chat (2)

`jn t id <pr f dl>` join (`lobby_<t>` or `crib_<uid>`) · `cr` create my crib · `lv` · `ms m` · `cp <pr>` · `ko u` · `se` · world sync `mv od pi ri ia pl`.
Presence is announced on board `<room id>` with `pj`, `cp`, `on`; departures with `pd` (left) or `of` (disconnected); `cd` closes a crib.

## Multiplayer games (`mpgames.py`)

Common to all: `jn pr c [bid]` join (no `bid`, `c="0"`: random opponent; no `bid`, `c="1"`: open a room, then invite with `u_inv`; `bid`: accept) ->
`jn r bid`; `oj n pr` opponent found (both clients open the game screen); `rp` ready; `sg` start; `go r` result; `ms m` -> `ms n m` chat bubble;
`pa` play again (sent to both once both asked); `lv` leave -> `go r="5"` during a game, `lv r="1"` outside.
Result codes: 0 win, 1 lose, 2 draw, 4 connection lost, 5 opponent left, 7 opponent idle, 9 idle.

| Plugin | Client -> server | Server -> client |
|---|---|---|
| 3 Boxing | `pe e h` action, damage | `pr k d z` delays, `nr pl ol ph oh` round (lives, health), `oe e h` action of the opponent and health left to the player hit, `pe e` forced action, `ps` `os` points |
| 4 Mahjong | `tr` + one or two `t x y z` | `ts s` all tiles (5 letters each: x y layer suit value, A = 0; sent before `rp`), `pt t` `ot t` turns, `tr`, `pi` `oi` points and lives, `fr t` freeze, `nm` no more matches |
| 5 Soccer | `cm d x` `sp x y z p` `bs c m lx d` | `cc c` role (1 kicker, 2 keeper; sent before `rp`, no `sg`), `nr` next shot, the three messages of the opponent, `ps` `os` |
| 6 Pool | `cs` cue, `sp` + balls shot, `er s p` + balls end of the shot, `pc` pocket | `nt u` whose turn, `cs` `sp` `pc` of the opponent, `ps` `os` |
| 8 Fight | `ping`, `rtt` ready (this game never sends `rp`), moves `_mv _st _jm _pu _ki _hb _ep _jk _sa _ht _sr _scr bl ul`, `_hr v` damage taken | `rd d` round, moves of the opponent, `ro p t` end of a round |
| 9 Chinese checkers | `mv pi x y`, `rt` move shown | `jn` also has `plyrs pi`, `nt p` turn, `mv p pi x y` |
| 11 Rasteroids | `fs` `jmp` `mv` `ws`, `dc` shot over, `ro go gor` end of a level or of the game | `nr l c` level, `tc t p` turn, the messages of the opponent. `go` has 0 and 1 the other way round |
| 12 Dominoes | `mv b s`, `rt` | `sg p t`, `sd b` hand, `nt p` turn, `mv`, `nb b` tiles drawn, `br n` tiles drawn by the opponent, `ed o` end of a round |

## World presence (14, ours)

`wp z x y f` I stand on node x,y of zone z with Funkey f · `wl` I left. Relayed to the players of the same zone as `wpm id n x y z f` and `wpx id`. Sent by the `worldplayers` mod of FunkeyReborn; the original game never sends it.
