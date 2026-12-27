#!/usr/bin/python3
"""Batocera service: put every display to sleep after N minutes without input, wake it on the next input.

Install:  see README.md next to this file
Settings (batocera.conf, optional):  displayidle.minutes=5

Monitors are put in power-save (DPMS off; displayidle.mode=black only dims them to black instead). Many monitors report
themselves as disconnected in power-save, and Batocera's hotplug handler (batocera-switch-screen-checker) would restart
EmulationStation. That handler skips an event when /tmp/no-hotplug exists, so we keep that file in place while the
screens sleep and for a while after they wake.
Why read input devices directly? X's idle timer ignores joysticks, and EmulationStation's screensaver doesn't run
while a game is open. Reading the encoders/guns/keyboards catches everything, in the menu and in games.
"""
import glob, os, select, signal, subprocess, sys, time

IGNORE = ("power button", "sleep button", "video bus", "hdmi", "hda ", "pc speaker", "wmi hotkeys", "lid switch")
LOG = "/var/log/displayidle.log"
ENV = {**os.environ, "DISPLAY": ":0.0"}
ES_LAUNCHER = "/usr/bin/emulationstation-standalone"
ES_FIX = "export SDL_VIDEO_ALLOW_SCREENSAVER=1  # displayidle: let screens sleep"


def find_display():
    """X is usually :0, but after an EmulationStation restart it can come back as :1, :2 ..."""
    try:
        socks = [os.path.join("/tmp/.X11-unix", f) for f in os.listdir("/tmp/.X11-unix") if f[1:].isdigit()]
        newest = max(socks, key=os.path.getmtime)
        ENV["DISPLAY"] = ":" + os.path.basename(newest)[1:]
    except Exception:
        pass


def ensure_es_fix():
    """EmulationStation's SDL wakes the screens every 30 s (XResetScreenSaver) unless this variable is set.
    The launcher lives in /usr, so a Batocera update removes the line; put it back (takes effect at the next boot)."""
    try:
        text = open(ES_LAUNCHER).read()
        if "SDL_VIDEO_ALLOW_SCREENSAVER" in text:
            return
        anchor = "export HOME=/userdata/system\n"
        if anchor in text:
            open(ES_LAUNCHER, "w").write(text.replace(anchor, anchor + ES_FIX + "\n", 1))
            subprocess.run(["batocera-save-overlay"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
            log("re-added SDL_VIDEO_ALLOW_SCREENSAVER to the ES launcher (active after next reboot)")
    except Exception as ex:
        log(f"could not patch ES launcher: {ex}")


def log(msg):
    with open(LOG, "a") as f:
        f.write(time.strftime("%H:%M:%S ") + msg + "\n")


def setting(key, default):
    try:
        v = subprocess.run(["batocera-settings-get", key], capture_output=True, text=True, timeout=10).stdout.strip()
        return v or default
    except Exception:
        return default


_outputs = []


def outputs():
    global _outputs
    find_display()
    try:
        out = subprocess.run(["xrandr", "--listactivemonitors"], capture_output=True, text=True, timeout=5, env=ENV).stdout
        found = [l.split()[-1] for l in out.splitlines()[1:] if l.strip()]
        if found:
            _outputs = found
    except Exception:
        pass
    return _outputs                                    # last known list if X is busy


def set_brightness(value):
    for o in outputs():
        try:
            subprocess.run(["xrandr", "--output", o, "--brightness", str(value)], env=ENV,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        except Exception as ex:
            log(f"xrandr {o} failed: {ex}")


GUARD = "/tmp/no-hotplug"
_guard_until = 0.0


def guard_loop():
    """Keep the hotplug handler's skip file present while needed (the handler deletes it each time it is used)."""
    held = False
    while True:
        if time.time() < _guard_until:
            if not os.path.exists(GUARD):
                open(GUARD, "w").close()
            held = True
        elif held:                                      # done: let real plug/unplug events through again
            try:
                os.remove(GUARD)
            except OSError:
                pass
            held = False
        time.sleep(0.2)


def xset(*args):
    find_display()
    try:
        subprocess.run(["xset", *args], env=ENV, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
    except Exception as ex:
        log(f"xset {' '.join(args)} failed: {ex}")


_layout = {}


def read_layout():
    """{output: (mode, pos, primary)} for the outputs X is showing right now."""
    find_display()
    lay = {}
    try:
        out = subprocess.run(["xrandr"], capture_output=True, text=True, timeout=5, env=ENV).stdout
    except Exception:
        return lay
    for l in out.splitlines():
        p = l.split()
        if len(p) > 2 and p[1] == "connected":
            geo = next((x for x in p[2:4] if "x" in x and "+" in x), None)
            if geo:
                size, x, y = geo.split("+")
                lay[p[0]] = (size, f"{x}x{y}", p[2] == "primary")
    return lay


def overlapping(lay):
    """Two screens at the same place: the card screen is covering (or covered by) the main one."""
    places = [pos for _, pos, _ in lay.values()]
    return len(places) != len(set(places))


def remember_layout():
    """Keep the layout while every connected screen is showing a picture."""
    global _layout
    lay = read_layout()
    if lay and len(lay) >= len(_layout) and not overlapping(lay):
        _layout = lay


def restore_layout():
    """Waking a monitor can make it drop off and come back; X then leaves it switched off (no mode).
    Put back any screen that was on before, at its old size and place."""
    now = read_layout()
    for o, (size, pos, primary) in _layout.items():
        if o not in now:
            args = ["xrandr", "--output", o, "--mode", size, "--pos", pos] + (["--primary"] if primary else [])
            try:
                subprocess.run(args, env=ENV, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
                log(f"{o} came back switched off - restored {size} at {pos}")
            except Exception as ex:
                log(f"could not restore {o}: {ex}")
    if overlapping(read_layout()):                      # the viewer places its screen beside the main one when it starts
        log("screens were on top of each other - restarting the card viewer")
        subprocess.run("batocera-services stop cardview; sleep 1; batocera-services start cardview", shell=True,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


_menu_restart = -1e9


def check_main_screen():
    """Plugging in or swapping a screen makes Batocera move the menu to it. If global.videooutput names another
    screen that is on, restart the menu so it goes back there. Never during a game; at most every 10 minutes."""
    global _menu_restart
    want = setting("global.videooutput", "")
    try:
        current = open("/var/run/switch_screen_current").read().strip()
    except OSError:
        return
    if not want or not current or current == want or want not in read_layout():
        return
    if time.monotonic() - _menu_restart < 600:
        return
    if subprocess.run(["pgrep", "-f", "emulatorlauncher"], stdout=subprocess.DEVNULL).returncode == 0:
        return
    r = subprocess.run(["curl", "-s", "-m", "5", "-o", "/dev/null", "-w", "%{http_code}", "http://127.0.0.1:1234/isIdle"],
                       capture_output=True, text=True)
    if r.stdout != "200":                               # menu not up yet, or busy
        return
    _menu_restart = time.monotonic()
    log(f"menu was on {current} instead of {want} - restarting it")
    subprocess.run(["curl", "-s", "-m", "5", "http://127.0.0.1:1234/quit"], stdout=subprocess.DEVNULL)


def restore_later():
    def go():
        for delay in (3, 10, 25):
            time.sleep(delay)
            restore_layout()
    import threading
    threading.Thread(target=go, daemon=True).start()


def screens(on, mode):
    global _guard_until
    if mode == "black":
        set_brightness(1 if on else 0)
        return
    _guard_until = float("inf")
    if on:
        xset("dpms", "force", "on")
        xset("-dpms")
        _guard_until = time.time() + 20                 # monitors re-announce themselves while waking
        restore_later()
    else:
        remember_layout()
        xset("dpms", "0", "0", "0")                     # no X timers: X ignores joysticks
        xset("+dpms")
        xset("dpms", "force", "off")


def any_screen_on():
    """True if the kernel shows a connected screen powered on (something other than us woke it)."""
    for c in glob.glob("/sys/class/drm/card*-*"):
        try:
            if open(c + "/status").read().strip() == "connected" and open(c + "/dpms").read().strip() == "On":
                return True
        except OSError:
            pass
    return False


def open_devices(evdev):
    devs = {}
    for path in evdev.list_devices():
        try:
            d = evdev.InputDevice(path)
        except OSError:
            continue
        if any(w in d.name.lower() for w in IGNORE):
            continue
        caps = d.capabilities()
        if evdev.ecodes.EV_KEY in caps or evdev.ecodes.EV_ABS in caps or evdev.ecodes.EV_REL in caps:
            devs[d.fd] = d
    return devs


def run(idle_seconds, mode):
    import evdev, threading
    threading.Thread(target=guard_loop, daemon=True).start()
    from evdev import ecodes as e
    devs, rescan, last_input, blank = open_devices(evdev), time.time() + 30, time.time(), False
    absinfo = {}
    recheck = time.time()
    rel_acc, rel_t = 0, time.time()

    def restore(*_):
        if blank:
            screens(True, mode)
            time.sleep(21)                              # guard_loop removes the skip file after its 20 s
        sys.exit(0)
    signal.signal(signal.SIGTERM, restore)
    signal.signal(signal.SIGINT, restore)
    remember_layout()
    layout_check = time.time() + 60
    log(f"started: {mode} after {idle_seconds:.0f}s, watching {len(devs)} devices, screens {sorted(_layout)}")
    while True:
        r, _, _ = select.select(list(devs), [], [], 1.0)
        active = False
        who = None
        for fd in r:
            d = devs.get(fd)
            try:
                for ev in d.read():
                    if ev.type == e.EV_KEY and ev.value == 1:
                        active = True
                    elif ev.type == e.EV_ABS:          # sticks/guns: a real move, not sensor jitter
                        key = (fd, ev.code)
                        if key not in absinfo:
                            try:
                                ai = d.absinfo(ev.code); span = max(1, ai.max - ai.min)
                            except Exception:
                                span = 2
                            absinfo[key] = [span, ev.value]
                        span, last = absinfo[key]
                        if abs(ev.value - last) > 0.25 * span:
                            active = True
                            absinfo[key][1] = ev.value
                        elif abs(ev.value - last) > 0:
                            absinfo[key][1] = last  # keep the reference point; slow drift doesn't count
                    elif ev.type == e.EV_REL:          # guns/trackballs/mice: ignore tiny jitter
                        if time.time() - rel_t > 1:
                            rel_acc, rel_t = 0, time.time()
                        rel_acc += abs(ev.value)
                        if rel_acc > 40:
                            active = True
                if active and who is None:
                    who = d.name
            except OSError:                            # device unplugged / recreated
                devs.pop(fd, None)
        now = time.time()
        if active:
            last_input = now
            if blank:
                screens(True, mode); blank = False
                log(f"input from {who} - displays restored")
        elif not blank and now - last_input >= idle_seconds:
            screens(False, mode); blank = True
            log("idle - displays blanked")
        if blank and mode != "black" and now >= recheck:   # something else woke a screen: put it back to sleep
            recheck = now + 5
            if any_screen_on():
                screens(False, mode)
                log("screen was switched on while asleep - back to sleep")
        if not blank and now >= layout_check:          # awake: a screen that lost its picture gets it back
            layout_check = now + 60
            restore_layout()
            check_main_screen()
            remember_layout()
        if now >= rescan:                              # pick up re-plugged/recreated devices (e.g. Sinden guns)
            for fd, d in open_devices(evdev).items():
                if all(x.path != d.path for x in devs.values()):
                    devs[fd] = d
            rescan = now + 30


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "start":
        pid = os.fork()
        if pid == 0:
            os.setsid()
            time.sleep(20)                              # let X/EmulationStation come up first
            ensure_es_fix()
            run(float(setting("displayidle.minutes", "5")) * 60, setting("displayidle.mode", "dpms"))
        open("/var/run/displayidle.pid", "w").write(str(pid))
    elif cmd == "stop":
        try:
            os.kill(int(open("/var/run/displayidle.pid").read()), signal.SIGTERM)
        except Exception:
            pass
    elif cmd == "test":                                 # displayidle test <seconds>: run in the foreground
        run(float(sys.argv[2]) if len(sys.argv) > 2 else 10, sys.argv[3] if len(sys.argv) > 3 else "dpms")
