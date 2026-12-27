#!/usr/bin/env python3
"""Rebuild data/mame2003plus-controls.json from MAME 2003-Plus's own game list.

  python3 tools/m2p_listxml.py <mame2003-plus checkout>

Reads metadata/mame2003-plus.xml (the list the core ships) and writes, for every game:
title, year, players, coins, control type, button count and parent. The cards use the button count to light only
the buttons a game really has, and the title/year when a system has no gamelist.xml yet.
Existing entries are kept unless the XML has the game.
"""
import json, os, sys
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(HERE, "data", "mame2003plus-controls.json")
SRC = sys.argv[1]
XML = os.path.join(SRC, "metadata", "mame2003-plus.xml")

old = json.load(open(OUT)) if os.path.exists(OUT) else {}
WAYS = {"joy2way": "2", "joy4way": "4", "joy8way": "8", "doublejoy2way": "2", "doublejoy4way": "4", "doublejoy8way": "8",
        "vjoy2way": "2", "doublejoy": "8"}
n = 0
for _, g in ET.iterparse(XML, events=("end",)):
    if g.tag != "game":
        continue
    name = g.get("name")
    inp = g.find("input")
    if name and inp is not None:
        ctl = inp.get("control", "")
        players = inp.get("players", "1")
        kind = "joy" if "joy" in ctl else (ctl or "joy")
        controls = [{"type": kind, "player": str(p), "buttons": inp.get("buttons", "0"), "ways": WAYS.get(ctl, "")}
                    for p in range(1, int(players or 1) + 1)]
        old[name] = {"desc": g.findtext("description") or name, "year": g.findtext("year") or "", "players": players,
                     "coins": inp.get("coins", ""), "controls": controls, "parent": g.get("cloneof")}
        n += 1
    g.clear()
json.dump(old, open(OUT, "w"), indent=0, ensure_ascii=False, sort_keys=True)
print(f"{OUT}: {len(old)} games ({n} from {XML})")
