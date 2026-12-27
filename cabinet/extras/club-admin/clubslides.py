#!/usr/bin/python3
"""clubslides.py start|stop - ES screensaver hook: loop club announcement slides on the button-card screen while idle."""
import glob, json, socket, sys
SOCK = "/var/run/cardview.sock"
SLIDES = sorted(glob.glob("/userdata/system/club/slides/small/*.png"))
DEFAULT = "/userdata/system/cardview/cards/_default.png"


def mpv(*cmds):
    try:
        s = socket.socket(socket.AF_UNIX)
        s.settimeout(2)
        s.connect(SOCK)
        for c in cmds:
            s.sendall((json.dumps({"command": c}) + "\n").encode())
        s.close()
    except OSError:
        pass


if sys.argv[1:] == ["start"] and SLIDES:
    cmds = [["set_property", "image-display-duration", 8], ["set_property", "loop-playlist", "inf"],
            ["loadfile", SLIDES[0], "replace"]] + [["loadfile", p, "append"] for p in SLIDES[1:]]
    mpv(*cmds)
elif sys.argv[1:] == ["stop"]:
    mpv(["set_property", "loop-playlist", "no"], ["set_property", "image-display-duration", "inf"],
        ["loadfile", DEFAULT, "replace"])
