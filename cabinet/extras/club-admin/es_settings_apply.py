#!/usr/bin/python3
"""es_settings_apply.py <es_settings.cfg> <state.json> <applied.json>  - only run while EmulationStation is stopped."""
import json, os, re, sys, time
import xml.etree.ElementTree as ET

F, STATE, APPLIED = sys.argv[1:4]
DATA = "/userdata/system/club"
COLLECTION = "Club Picks"
st = {"kiosk": False, "passkey": "uuddlrlrba", "theme": "", "idle_minutes": 3, "bgmusic": True, "attract_sound": False}
st.update(json.load(open(STATE)) if os.path.exists(STATE) else {})

tree = ET.parse(F)
root = tree.getroot()


def put(tag, name, value):
    for e in list(root):
        if e.get("name") == name:
            root.remove(e)
    if value is not None:
        ET.SubElement(root, tag, {"name": name, "value": str(value).lower() if tag == "bool" else str(value)})


def all_systems():
    names = set()
    try:
        for s in ET.parse("/usr/share/emulationstation/es_systems.cfg").getroot().iter("system"):
            n = s.findtext("name")
            if n:
                names.add(n)
    except ET.ParseError:
        pass
    return sorted(names)


ATTRACT = f"{DATA}/attract"   # built by clubadmin.py: game clips, club videos, announcement clips
attract = os.path.isdir(ATTRACT) and any(f.lower().endswith((".mp4", ".mkv", ".webm")) for f in os.listdir(ATTRACT))
if st["kiosk"]:
    put("string", "UIMode", "Kiosk")
    put("string", "UIMode_passkey", st["passkey"])
    put("string", "HiddenSystems", ";".join(all_systems()))   # only the Club Picks collection stays visible
    put("string", "CollectionSystemsAuto", "")
    put("string", "StartupSystem", COLLECTION)
else:
    put("string", "UIMode", "Full")
    put("string", "HiddenSystems", None)
    put("string", "CollectionSystemsAuto", None)
    put("string", "StartupSystem", None)
if "scrape_videos" in st:   # admin/scrape helper: also download game video clips when scraping
    put("bool", "ScrapeVideos", bool(st["scrape_videos"]))
put("string", "CollectionSystemsCustom", COLLECTION)
put("bool", "UseCustomCollectionsSystem", False)
if st.get("theme"):
    put("string", "ThemeSet", st["theme"])
put("bool", "audio.bgmusic", bool(st.get("bgmusic", True)))
# idle (attract mode): random clips from the attract folder; slideshow of announcements if it is empty.
# The 5" screen loops the announcement slides either way (screensaver-start script).
put("string", "ScreenSaverBehavior", "random video" if attract else "slideshow")
put("int", "ScreenSaverTime", int(st.get("idle_minutes", 3)) * 60000)
put("bool", "SlideshowScreenSaverCustomImageSource", True)
put("string", "SlideshowScreenSaverImageDir", f"{DATA}/slides/main")
put("string", "SlideshowScreenSaverImageFilter", ".png,.jpg")
put("bool", "SlideshowScreenSaverRecurse", False)
put("int", "ScreenSaverSwapImageTimeout", 10000)
put("bool", "SlideshowScreenSaverCustomVideoSource", True)
put("string", "SlideshowScreenSaverVideoDir", ATTRACT)
put("string", "SlideshowScreenSaverVideoFilter", ".mp4,.mkv,.webm")
put("bool", "SlideshowScreenSaverVideoRecurse", False)
put("int", "ScreenSaverSwapVideoTimeout", 30000)
put("bool", "ScreenSaverVideoMute", not st.get("attract_sound", False))
put("bool", "SlideshowScreenSaverGameName", False)
put("bool", "SaveGamelistsOnExit", True)

ET.indent(tree, "\t")
tree.write(F + ".tmp", encoding="utf-8", xml_declaration=True)
os.replace(F + ".tmp", F)
json.dump({"state": st, "at": time.strftime("%Y-%m-%d %H:%M")}, open(APPLIED, "w"))
print("es_settings updated:", "kiosk" if st["kiosk"] else "full")
