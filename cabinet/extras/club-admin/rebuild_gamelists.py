#!/usr/bin/python3
"""rebuild_gamelists.py [roms_dir]  - only run while EmulationStation is stopped.

Links scraped media already on disk (images/<rom>-image.png, -thumb, -marquee, videos/<rom>-video.mp4,
manuals/<rom>-manual.pdf) into each system's gamelist.xml. Existing entries and tags are kept; only missing
media tags are added. Needed when ES was killed before it could save a scrape's results.
"""
import os, shutil, sys
import xml.etree.ElementTree as ET

ROMS = sys.argv[1] if len(sys.argv) > 1 else "/userdata/roms"
TAGS = {"image": "image", "thumb": "thumbnail", "marquee": "marquee", "video": "video", "manual": "manual",
        "fanart": "fanart", "titleshot": "titleshot", "boxback": "boxback", "map": "map", "bezel": "bezel",
        "cartridge": "cartridge", "wheel": "wheel"}
MEDIA_DIRS = ("images", "videos", "manuals")
added_total = 0

for system in sorted(os.listdir(ROMS)):
    sdir = os.path.join(ROMS, system)
    if not os.path.isdir(sdir):
        continue
    media = {}   # rom stem -> {tag: ./relpath}
    for md in MEDIA_DIRS:
        mdir = os.path.join(sdir, md)
        if not os.path.isdir(mdir):
            continue
        for fn in os.listdir(mdir):
            stem, _ = os.path.splitext(fn)
            if "-" not in stem:
                continue
            rom, kind = stem.rsplit("-", 1)
            if kind in TAGS:
                media.setdefault(rom, {})[TAGS[kind]] = f"./{md}/{fn}"
    if not media:
        continue
    roms = {}
    for fn in os.listdir(sdir):
        if fn in MEDIA_DIRS or fn == "gamelist.xml" or fn.startswith("."):
            continue
        stem = os.path.splitext(fn)[0] if os.path.isfile(os.path.join(sdir, fn)) else fn
        roms.setdefault(stem, f"./{fn}")
    gl = os.path.join(sdir, "gamelist.xml")
    try:
        tree = ET.parse(gl)
        root = tree.getroot()
    except (OSError, ET.ParseError):
        root = ET.Element("gameList")
        tree = ET.ElementTree(root)
    by_path = {g.findtext("path"): g for g in root.findall("game")}
    added = 0
    for stem, tags in media.items():
        path = roms.get(stem)
        if not path:
            continue
        g = by_path.get(path)
        if g is None:
            g = ET.SubElement(root, "game")
            ET.SubElement(g, "path").text = path
            by_path[path] = g
        for tag, rel in tags.items():
            if g.find(tag) is None:
                ET.SubElement(g, tag).text = rel
                added += 1
    if added:
        if os.path.exists(gl) and not os.path.exists(gl + ".bak-rebuild"):
            shutil.copy2(gl, gl + ".bak-rebuild")
        ET.indent(tree, "\t")
        tree.write(gl + ".tmp", encoding="utf-8", xml_declaration=True)
        os.replace(gl + ".tmp", gl)
        print(f"{system}: {added} media links added")
        added_total += added
print("total media links added:", added_total)
