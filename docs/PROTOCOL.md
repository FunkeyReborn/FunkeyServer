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

## Dominoes (12)

`jn rp rt mv pa lv ms fp`, the server deals and referees, the opponent is FunkeyBot.
