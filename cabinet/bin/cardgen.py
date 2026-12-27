#!/usr/bin/python3
"""cardgen (v2) - draw per-game button cards for EVERY system on a Batocera cabinet. Pillow only.

  cardgen.py [--system NAME] [--only rom1,rom2] [--out DIR] [--report]

Everything cabinet-specific is DISCOVERED, not hand-entered:
  panel.json            physical position -> evdev code (from the press wizard)
  es_input.cfg          EmulationStation: ES input name -> evdev code          (menu functions)
  retroarchcustom.cfg   RetroArch: RetroPad button / hotkey -> joystick index   (in-game buttons + hotkeys)
  /usr/share/evmapy     key-mapper files for non-RetroArch ports               (port hotkeys)
  configgen defaults    which emulator/core each system uses
Curated data (shipped with the kit):
  profiles.json         per core: RetroPad -> button name on the original hardware
  gamedb.json           per game: native button -> what it does ("1": "Fire", "B": "Jump")
Writes: <out>/<system>/<rom>.png (in game), <out>/<system>/<rom>.browse.png (in menu), <out>/_default.png
"""
import argparse, glob, json, os, re, textwrap
import xml.etree.ElementTree as ET
from PIL import Image, ImageDraw, ImageFont

BASE = os.environ.get("CARDVIEW_BASE", "/userdata/system/cardview")
ES_INPUT = "/userdata/system/configs/emulationstation/es_input.cfg"
if not os.path.exists(ES_INPUT):   # fresh install: ES uses its built-in copy until the user remaps a controller
    ES_INPUT = "/usr/share/emulationstation/es_input.cfg"
RA_CFG = "/userdata/system/configs/retroarch/retroarchcustom.cfg"
BATO_CONF = "/userdata/system/batocera.conf"
DEFAULTS = ["/usr/share/batocera/configgen/configgen-defaults.yml", "/usr/share/batocera/configgen/configgen-defaults-arch.yml"]
EVMAPY = "/usr/share/evmapy"
ES_SYSTEMS = "/usr/share/emulationstation/es_systems.cfg"
FONT_B = "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf"
FONT_C = "/usr/share/fonts/dejavu/DejaVuSansCondensed-Bold.ttf"
BG, PANEL, DIM, DIMRING, YELLOW, CYAN, GREY = (11, 11, 16), (22, 22, 31), (30, 30, 38), (48, 48, 58), (255, 210, 63), (127, 224, 255), (170, 170, 170)
PADS = ["b", "a", "y", "x", "l", "r", "select", "start"]
SKIP_SYSTEMS = {"imageviewer", "kodi", "flatpak", "steam"}


# ---------------------------------------------------------------- keyboard encoders
# EmulationStation stores keyboard keys as SDL keycodes, RetroArch as key names; the wizard records evdev codes.
try:
    from evdev import ecodes as _ec
except ImportError:  # pragma: no cover
    _ec = None
_SDL_SPECIAL = {8: "BACKSPACE", 9: "TAB", 13: "ENTER", 27: "ESC", 32: "SPACE", 39: "APOSTROPHE", 44: "COMMA", 45: "MINUS",
                46: "DOT", 47: "SLASH", 59: "SEMICOLON", 61: "EQUAL", 91: "LEFTBRACE", 92: "BACKSLASH", 93: "RIGHTBRACE",
                96: "GRAVE", 1073741903: "RIGHT", 1073741904: "LEFT", 1073741905: "DOWN", 1073741906: "UP",
                1073742048: "LEFTCTRL", 1073742049: "LEFTSHIFT", 1073742050: "LEFTALT", 1073742052: "RIGHTCTRL",
                1073742053: "RIGHTSHIFT", 1073742054: "RIGHTALT"}
_RA_SPECIAL = {"space": "SPACE", "enter": "ENTER", "escape": "ESC", "backspace": "BACKSPACE", "tab": "TAB",
               "ctrl": "LEFTCTRL", "lctrl": "LEFTCTRL", "rctrl": "RIGHTCTRL", "alt": "LEFTALT", "lalt": "LEFTALT",
               "ralt": "RIGHTALT", "shift": "LEFTSHIFT", "lshift": "LEFTSHIFT", "rshift": "RIGHTSHIFT", "up": "UP",
               "down": "DOWN", "left": "LEFT", "right": "RIGHT", "minus": "MINUS", "equals": "EQUAL", "comma": "COMMA",
               "period": "DOT", "slash": "SLASH", "semicolon": "SEMICOLON", "quote": "APOSTROPHE", "backquote": "GRAVE",
               "leftbracket": "LEFTBRACE", "rightbracket": "RIGHTBRACE", "backslash": "BACKSLASH"}


# RetroArch's built-in keyboard binds, used when retroarchcustom.cfg doesn't override them
RA_KEY_DEFAULTS = {"input_player1_a": "x", "input_player1_b": "z", "input_player1_y": "a", "input_player1_x": "s",
                   "input_player1_l": "q", "input_player1_r": "w", "input_player1_start": "enter",
                   "input_player1_select": "rshift", "input_exit_emulator": "escape", "input_menu_toggle": "f1",
                   "input_save_state": "f2", "input_load_state": "f4", "input_reset": "h", "input_enable_hotkey": ""}


def _key(name):
    return getattr(_ec, "KEY_" + name, None) if _ec and name else None


def sdl_to_evdev(k):
    if 97 <= k <= 122 or 48 <= k <= 57:
        return _key(chr(k).upper())
    if 1073741882 <= k <= 1073741893:     # F1..F12
        return _key(f"F{k - 1073741881}")
    return _key(_SDL_SPECIAL.get(k))


def ra_key_to_evdev(name):
    name = (name or "").strip().lower()
    if len(name) == 1 and name.isalnum():
        return _key(name.upper())
    if name.startswith("num") and name[3:].isdigit():
        return _key(name[3:])
    if name.startswith("f") and name[1:].isdigit():
        return _key(name.upper())
    return _key(_RA_SPECIAL.get(name))


# ---------------------------------------------------------------- discovery
def es_config(hint, keyboard=False):
    """(ES input name -> evdev code, joystick index -> evdev code) for the first ES config matching the encoder."""
    names, ids = {}, {}
    if os.path.exists(ES_INPUT):
        for cfg in ET.parse(ES_INPUT).getroot().findall("inputConfig"):
            if keyboard:
                if cfg.get("type") != "keyboard":
                    continue
                for i in cfg.findall("input"):
                    code = sdl_to_evdev(int(i.get("id", "0"))) if i.get("type") == "key" else None
                    if code:
                        names.setdefault(i.get("name"), code)
                break
            if hint.lower() in (cfg.get("deviceName") or "").lower():
                for i in cfg.findall("input"):
                    if i.get("type") == "button" and i.get("code"):
                        names.setdefault(i.get("name"), int(i.get("code")))
                        ids[int(i.get("id"))] = int(i.get("code"))
                break
    return names, ids


def ra_settings():
    out = {}
    if os.path.exists(RA_CFG):
        for line in open(RA_CFG, errors="replace"):
            m = re.match(r'\s*([a-z0-9_]+)\s*=\s*"?([^"\n]*)"?', line)
            if m:
                out[m.group(1)] = m.group(2).strip()
    return out


def system_cores():
    """system -> {emulator, core} from configgen defaults + batocera.conf overrides."""
    import yaml
    res = {}
    for p in DEFAULTS:
        if os.path.exists(p):
            for k, v in (yaml.safe_load(open(p)) or {}).items():
                if isinstance(v, dict):
                    res.setdefault(k, {}).update({x: v[x] for x in ("emulator", "core") if v.get(x)})
    if not res and os.path.exists(ES_SYSTEMS):   # v39+: no configgen-defaults.yml; the menu's system list marks the defaults
        for sy in ET.parse(ES_SYSTEMS).getroot().findall("system"):
            for em in sy.iter("emulator"):
                core = next((c.text for c in em.iter("core") if c.get("default") == "true"), None)
                if core:
                    res.setdefault(sy.findtext("name"), {}).update({"emulator": em.get("name"), "core": core})
    if os.path.exists(BATO_CONF):
        for line in open(BATO_CONF, errors="replace"):
            m = re.match(r"^([a-z0-9_]+)\.(emulator|core)=(.+)$", line.strip())
            if m:
                res.setdefault(m.group(1), {})[m.group(2)] = m.group(3)
    return res


def evmapy_hotkeys(system, es_pos, targets):
    """Hotkey combos from /usr/share/evmapy/<system>.keys -> [(position or name, label)], or None if no file.
    Batocera v39+ (hotkeygen) keeps the shared combos in hotkeys.keys: used when a system has no file of its own."""
    p = f"{EVMAPY}/{system}.keys"
    if not os.path.exists(p):
        p = f"{EVMAPY}/hotkeys.keys"
    if not os.path.exists(p):
        return None
    items = []
    for a in json.load(open(p)).get("actions_player1", []):
        trig = a.get("trigger")
        if not isinstance(trig, list) or "hotkey" not in trig:
            continue
        other = [t for t in trig if t != "hotkey"][0]
        tgt = a.get("target")
        key = "+".join(tgt) if isinstance(tgt, list) else ("killall" if "killall" in str(tgt) else str(tgt))
        label = targets.get(key)
        if label:
            items.append((es_pos.get(other) or other.upper(), label))
    return items


# ---------------------------------------------------------------- drawing helpers
def font(path, size):
    return ImageFont.truetype(path, max(8, int(size)))


def hexrgb(h):
    h = h.lstrip("#"); return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def fit(d, text, path, size, max_w, min_size=9):
    while size > min_size and d.textlength(text, font=font(path, size)) > max_w:
        size -= 0.5
    return font(path, size)


def clean_name(n):
    n = re.sub(r"\s*\((rev|revision|set|version|ver|world|us|usa|euro|europe|japan|bootleg|unl|aetherbyte|tsone|shiru)[^)]*\)", "", n or "", flags=re.I)
    return re.sub(r"\s*\([^)]*\b(set|rev|ver)\b[^)]*\)", "", n).strip()


def draw_button(d, cx, cy, r, color, face, used, s):
    d.ellipse([cx - r - 6 * s, cy - r - 6 * s, cx + r + 6 * s, cy + r + 6 * s], fill=(68, 68, 78) if used else DIMRING)
    d.ellipse([cx - r - 3 * s, cy - r - 3 * s, cx + r + 3 * s, cy + r + 3 * s], fill=(17, 17, 17))
    if used:
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=color)
        d.chord([cx - r, cy - r, cx + r, cy + r], 20, 160, fill=tuple(max(0, c - 55) for c in color))
        d.ellipse([cx - r * 0.86, cy - r * 0.9, cx + r * 0.86, cy + r * 0.7], fill=color)
        if face:
            d.text((cx, cy - r * 0.08), str(face), font=fit(d, str(face), FONT_B, r * 0.62, r * 1.5, 8),
                   fill=tuple(int(c * 0.45) for c in color), anchor="mm")
    else:
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=DIM)


def header(d, W, s, title, meta=""):
    hh = int(60 * s)
    d.rectangle([0, 0, W, hh], fill=PANEL)
    d.rectangle([0, hh, W, hh + int(3 * s)], fill=(40, 40, 52))
    mf = font(FONT_B, 20 * s)
    mw = d.textlength(meta, font=mf) if meta else 0
    d.text((24 * s, hh / 2), title, font=fit(d, title, FONT_B, 30 * s, W - mw - 60 * s, 16), fill="white", anchor="lm")
    if meta:
        d.text((W - 24 * s, hh / 2), meta, font=mf, fill=GREY, anchor="rm")
    return hh


def panel(d, pnl, x0, x1, top, s, labels, faces, above_names, r_max=33, label_size=19):
    """Draw the control panel. labels/faces: position -> text.
    Extra buttons (pnl["above"]) go above the rows by default; panel.json "extra_places" can put one on the
    "side" or the "front" (drawn as a tagged row under the buttons), and "extra_tags" names its physical spot."""
    rows = pnl["rows"]
    cols = max(len(r) for r in rows)
    colw = (x1 - x0) / cols
    centers = [x0 + colw * (i + 0.5) for i in range(cols)]
    places, tags = pnl.get("extra_places", {}), pnl.get("extra_tags", {})
    extras = list(zip(pnl.get("above", []), above_names))
    top_x = [(pos, nm) for pos, nm in extras if places.get(pos, "above") == "above"]
    low_x = [(pos, nm) for pos, nm in extras if places.get(pos, "above") != "above"]
    r = int(min(r_max * s, colw * 0.21))

    def pills(items, y, w, h, tagged):
        if not items:
            return
        if len(items) == 2 and not tagged:
            xs = [centers[0] + colw * 0.5, centers[-1] - colw * 0.5] if cols >= 2 else centers
        else:
            step = (x1 - x0) / len(items)
            xs = [x0 + step * (i + 0.5) for i in range(len(items))]
        for x, (pos, name) in zip(xs, items):
            if tagged:
                tag = tags.get(pos, pos.replace("above-", "").upper())
                d.text((x, y), tag, font=fit(d, tag, FONT_C, 12 * s, w), fill=(150, 160, 175), anchor="ma")
                yy = y + 15 * s
            else:
                yy = y
            if not name and not tagged:
                continue
            on = bool(name)
            d.rounded_rectangle([x - w / 2, yy, x + w / 2, yy + h], radius=h / 2, fill=(58, 58, 70) if on else (30, 30, 36),
                                outline=(120, 120, 130) if on else (60, 60, 68), width=max(1, int(2 * s)))
            if on:
                d.text((x, yy + h / 2), name, font=fit(d, name, FONT_B, 15 * s, w - 10 * s), fill="white", anchor="mm")

    pill_w, pill_h = 112 * s, 30 * s
    pills(top_x, top, pill_w, pill_h, False)
    y = top + (pill_h + 10 * s if top_x else 0) + r
    label_gap = 8 * s + 2 * label_size * s * 1.08 + 4 * s   # room for two label lines under each button
    for row in rows:
        for i, pos in enumerate(row):
            used = pos in labels
            draw_button(d, centers[i], y, r, hexrgb(pnl["colors"].get(pos, "#cccccc")), faces.get(pos, ""), used, s)
            if used:
                for li, line in enumerate(textwrap.wrap(labels[pos], width=16)[:2]):
                    d.text((centers[i], y + r + 8 * s + li * label_size * s * 1.08), line,
                           font=fit(d, line, FONT_C, label_size * s, colw - 10 * s, 10), fill="white", anchor="ma")
        y += r * 2 + max(40 * s, label_gap)
    pills(low_x, y - r - 4 * s, min(150 * s, (x1 - x0) / max(1, len(low_x)) - 10 * s), pill_h, True)


def strip(d, pnl, W, s, y, title, items):
    """One-line combo strip; items: [(position-or-text, label)]; text shrinks to fit."""
    fs = 15.0
    while True:
        tf, itf, pf = font(FONT_B, fs * s), font(FONT_C, fs * s), font(FONT_B, (fs - 3) * s)
        need = 30 * s + d.textlength(title, font=tf) + 18 * s
        for ref, label in items:
            need += (28 * s if ref in pnl["colors"] else d.textlength(str(ref), font=pf) + 20 * s) + d.textlength(label, font=itf) + 20 * s
        if need <= W - 30 * s or fs <= 10:
            break
        fs -= 0.5
    d.rounded_rectangle([16 * s, y, W - 16 * s, y + 42 * s], radius=10 * s, fill=PANEL)
    cy, x = y + 21 * s, 30 * s
    d.text((x, cy), title, font=tf, fill=YELLOW, anchor="lm")
    x += d.textlength(title, font=tf) + 18 * s
    for ref, label in items:
        if ref in pnl["colors"]:
            d.ellipse([x, cy - 11 * s, x + 22 * s, cy + 11 * s], fill=hexrgb(pnl["colors"][ref]), outline=(17, 17, 17), width=max(1, int(2 * s)))
            x += 28 * s
        else:
            pw = d.textlength(str(ref), font=pf) + 14 * s
            d.rounded_rectangle([x, cy - 11 * s, x + pw, cy + 11 * s], radius=11 * s, fill=(58, 58, 70), outline=(120, 120, 130))
            d.text((x + pw / 2, cy), str(ref), font=pf, fill="white", anchor="mm")
            x += pw + 6 * s
        d.text((x, cy), label, font=itf, fill="white", anchor="lm")
        x += d.textlength(label, font=itf) + 20 * s


def footer(d, W, H, s, text):
    if text:
        d.text((W / 2, H - 18 * s), text, font=fit(d, text, FONT_C, 18 * s, W - 40 * s, 10), fill=CYAN, anchor="mm")


# ---------------------------------------------------------------- cards
def game_card(ctx, g):
    W, H = ctx["size"]; s = min(W / 800, H / 480)
    img = Image.new("RGB", (W, H), BG); d = ImageDraw.Draw(img)
    meta = "  ·  ".join(x for x in [g["year"], (g["players"] + "P") if g["players"] else ""] if x)
    hh = header(d, W, s, g["title"], meta)
    # extra buttons: show a numbered game button only if this game uses it; COIN/START etc. always
    above = [(f if (p in g["labels"] or not f.isdigit()) else "") for p in ctx["panel"]["above"] for f in [g["faces"].get(p, "")]]
    panel(d, ctx["panel"], 20 * s, W - 20 * s, hh + 12 * s, s, g["labels"], g["faces"], above)
    if g["hotkeys"]:
        # small buttons have no colour dot: show their name (START, COIN...) instead of the position id
        items = [(ref if ref in ctx["panel"]["colors"] else (g["faces"].get(ref) or g.get("above_names", {}).get(ref) or ref), label)
                 for ref, label in g["hotkeys"]]
        strip(d, ctx["panel"], W, s, H - 88 * s, f"IN GAME  hold {g['hotkey_name']} +", items)
    note = g["note"]
    if "made for" in note.lower():
        foot = note
    else:
        foot = "  ·  ".join(x for x in [g["stick"].upper(), note or g["menu_note"]] if x)
    footer(d, W, H, s, foot)
    return img


def browse_card(ctx, g, art):
    W, H = ctx["size"]; s = min(W / 800, H / 480)
    img = Image.new("RGB", (W, H), BG); d = ImageDraw.Draw(img)
    hh = header(d, W, s, g["title"])
    lw = int(W * 0.40)
    box = (int(20 * s), int(hh + 18 * s), lw - int(10 * s), int(H - 120 * s))
    if art and os.path.exists(art):
        try:
            sh = Image.open(art).convert("RGB"); sh.thumbnail((box[2] - box[0], box[3] - box[1]))
            ox = box[0] + (box[2] - box[0] - sh.width) // 2; oy = box[1] + (box[3] - box[1] - sh.height) // 2
            d.rectangle([ox - 3, oy - 3, ox + sh.width + 2, oy + sh.height + 2], fill="white"); img.paste(sh, (ox, oy))
        except OSError:
            pass
    nb = len(g["labels"])
    facts = [x for x in [g["year"], (g["players"] + " players") if g["players"] else "", g["system_label"],
                         (f"{nb} button{'s' if nb != 1 else ''}" if nb else "joystick only"), g["stick"]] if x]
    fy = H - 108 * s
    for i in range(0, len(facts), 2):
        line = "  ·  ".join(facts[i:i + 2])
        d.text(((box[0] + box[2]) / 2, fy), line, font=fit(d, line, FONT_C, 18 * s, lw - 30 * s, 10), fill=GREY, anchor="ma")
        fy += 26 * s
    rx0, rw = lw + 10 * s, W - lw - 30 * s
    d.rounded_rectangle([rx0, hh + 16 * s, rx0 + rw, hh + 62 * s], radius=10 * s, fill=(33, 52, 33))
    bf = font(FONT_B, 20 * s); txt = "PRESS        TO PLAY"; tx = rx0 + rw / 2
    d.text((tx, hh + 39 * s), txt, font=bf, fill="white", anchor="mm")
    launch = ctx["menu_pos"].get("b")
    if launch:
        dx = tx - d.textlength(txt, font=bf) / 2 + d.textlength("PRESS   ", font=bf) + 11 * s
        d.ellipse([dx - 11 * s, hh + 28 * s, dx + 11 * s, hh + 50 * s], fill=hexrgb(ctx["panel"]["colors"].get(launch, "#e53935")),
                  outline=(17, 17, 17), width=max(1, int(2 * s)))
    above = [ctx["menu_labels"].get(p, "") for p in ctx["panel"]["above"]]
    mlabels = {p: v for p, v in ctx["menu_labels"].items() if p not in ctx["panel"]["above"]}
    panel(d, ctx["panel"], rx0, rx0 + rw, hh + 78 * s, s, mlabels, {}, above, r_max=27, label_size=16)
    footer(d, W, H, s, "Joystick: move through the list  ·  Hold the launch button for game options")
    return img


def menu_card(ctx):
    W, H = ctx["size"]; s = min(W / 800, H / 480)
    img = Image.new("RGB", (W, H), BG); d = ImageDraw.Draw(img)
    hh = header(d, W, s, "How to use the menu")
    above = [ctx["menu_labels"].get(p, "") for p in ctx["panel"]["above"]]
    mlabels = {p: v for p, v in ctx["menu_labels"].items() if p not in ctx["panel"]["above"]}
    panel(d, ctx["panel"], 20 * s, W - 20 * s, hh + 12 * s, s, mlabels, {}, above)
    footer(d, W, H, s, "Joystick: move  ·  pick a system, then a game, and launch it")
    return img


# ---------------------------------------------------------------- main
def load_gamelist(system):
    """Visible games whose file exists: rom name (file name without extension) -> gamelist fields."""
    out = {}
    p = f"/userdata/roms/{system}/gamelist.xml"
    if os.path.exists(p):
        for g in ET.parse(p).getroot().findall("game"):
            path = g.findtext("path") or ""
            rom = os.path.splitext(os.path.basename(path))[0]
            if not rom or g.findtext("hidden") == "true" or not os.path.exists(os.path.join(f"/userdata/roms/{system}", path)):
                continue
            out[rom] = {k: g.findtext(k) for k in ("name", "players", "releasedate", "image")}
    # ROM files the gamelist doesn't list (no gamelist yet, e.g. the menu never shut down cleanly)
    folder = f"/userdata/roms/{system}"
    mame = {}
    if system in ("mame", "fbneo", "neogeo") and os.path.exists(f"{BASE}/mame2003plus-controls.json"):
        mame = json.load(open(f"{BASE}/mame2003plus-controls.json"))
    skip_ext = {".xml", ".txt", ".cfg", ".png", ".jpg", ".jpeg", ".mp4", ".pdf", ".md", ".keys", ".srm", ".state", ".sav", ".dat", ".ini"}
    for f in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
        rom, ext = os.path.splitext(f)
        if rom in out or f.startswith((".", "_")) or ext.lower() in skip_ext or os.path.isdir(os.path.join(folder, f)):
            continue
        m = mame.get(rom, {})
        img = next((f"./images/{rom}-image{e}" for e in (".png", ".jpg") if os.path.exists(f"{folder}/images/{rom}-image{e}")), "")
        out[rom] = {"name": m.get("desc") or rom.replace("_", " "), "players": m.get("players") or "",
                    "releasedate": m.get("year") or "", "image": img}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--system", default="")
    ap.add_argument("--only", default="")
    ap.add_argument("--out", default=f"{BASE}/cards")
    ap.add_argument("--report", action="store_true", help="print discovered mappings only")
    a = ap.parse_args()

    pnl = json.load(open(f"{BASE}/panel.json"))
    prof = json.load(open(f"{BASE}/profiles.json"))
    db = json.load(open(f"{BASE}/gamedb.json"))
    mctl = json.load(open(f"{BASE}/mame2003plus-controls.json")) if os.path.exists(f"{BASE}/mame2003plus-controls.json") else {}
    size = (pnl["screen"]["width"], pnl["screen"]["height"])
    pos_of = {code: pos for pos, code in pnl["codes"].items()}
    pal = ["#1e88e5", "#fdd835", "#f4f4f4", "#43a047", "#e53935", "#8e24aa", "#fb8c00", "#00acc1", "#6d4c41", "#d81b60"]
    pnl.setdefault("colors", {})
    for i, p in enumerate(p for row in pnl["rows"] for p in row):
        pnl["colors"].setdefault(p, pal[i % len(pal)])

    # menu (EmulationStation) functions -> positions
    keyboard = pnl.get("device_type") == "keyboard"
    es_names, es_ids = es_config(pnl.get("device_hint", ""), keyboard)
    es_pos = {name: pos_of[c] for name, c in es_names.items() if c in pos_of}
    menu_labels = {}
    for name, label in prof["es_functions"].items():
        p = es_pos.get(name)
        if not name.startswith("_") and p and p not in menu_labels:
            menu_labels[p] = label
    menu_pos = {name: es_pos.get(name) for name in ("b", "a")}

    # RetroArch RetroPad buttons + hotkeys -> positions (RetroArch joystick index -> evdev code via the ES id table)
    ra = ra_settings()
    def ra_pos(key):
        if keyboard:   # input_player1_a = "x"  /  input_exit_emulator = "escape"
            k = key[:-4] if key.endswith("_btn") else key
            return pos_of.get(ra_key_to_evdev(ra.get(k, RA_KEY_DEFAULTS.get(k, ""))))
        v = ra.get(key, "")
        return pos_of.get(es_ids.get(int(v))) if v.lstrip("-").isdigit() else None
    ra_pad_pos = {pad: ra_pos(f"input_player1_{pad}_btn") for pad in PADS}
    # RetroArch file missing (no game run yet) or not refreshed: Batocera writes the ES button of the same name
    for pad, es_name in (("l", "pageup"), ("r", "pagedown"), ("a", "a"), ("b", "b"), ("x", "x"), ("y", "y"),
                         ("start", "start"), ("select", "select")):
        ra_pad_pos[pad] = ra_pad_pos.get(pad) or es_pos.get(es_name)
    ra_hot = [(p, label) for k, label in prof["retroarch_hotkeys"].items() if (p := ra_pos(f"input_{k}_btn"))]
    if not ra_hot:   # v39+: RetroArch hotkeys come from hotkeygen's shared combos, not retroarchcustom.cfg
        ra_hot = [(p, l) for p, l in (evmapy_hotkeys("_shared_", es_pos, prof["evmapy_targets"]) or []) if not isinstance(p, str) or "-" in p]
    swap = ra.get("menu_swap_ok_cancel_buttons") == "true"
    pause_note = "Pause menu: joystick = move, " + ", ".join(
        f"{p.replace('-', ' ')} = {t}" for p, t in [(ra_pad_pos.get("b"), "OK" if swap else "back"), (ra_pad_pos.get("a"), "back" if swap else "OK")] if p)

    if a.report:
        print("menu functions   :", menu_labels)
        print("retroarch pads   :", ra_pad_pos)
        print("retroarch hotkeys:", ra_hot, "| hotkey button:", ra_pos("input_enable_hotkey_btn"))
        return

    cores = system_cores()
    ctx = {"panel": pnl, "size": size, "menu_labels": menu_labels, "menu_pos": menu_pos}
    systems = [a.system] if a.system else sorted({os.path.basename(os.path.dirname(p)) for p in glob.glob("/userdata/roms/*/gamelist.xml")}
                                                  | {os.path.basename(d.rstrip("/")) for d in glob.glob("/userdata/roms/*/") if any(
                                                      not f.startswith((".", "_")) and os.path.isfile(os.path.join(d, f)) and not f.endswith((".txt", ".xml"))
                                                      for f in os.listdir(d))})
    total, missing = 0, []
    for system in systems:
        if system in SKIP_SYSTEMS:
            continue
        gl = load_gamelist(system)
        if not gl:
            continue
        emu = cores.get(system, {})
        core = emu.get("core", "")
        cp = prof["cores"].get(core) if emu.get("emulator") == "libretro" else None
        evh = evmapy_hotkeys(system, es_pos, prof["evmapy_targets"])
        os.makedirs(f"{a.out}/{system}", exist_ok=True)
        roms = [x for x in a.only.split(",") if x] or sorted(gl)
        n = 0
        for rom in roms:
            if rom not in gl:
                continue
            e, g = db.get(f"{system}/{rom}", {}), gl[rom]
            faces, labels, game_above = {}, {}, {}
            if cp:   # RetroArch core: RetroPad -> position (RetroArch config) -> native name (core profile)
                for pad, native in cp["buttons"].items():
                    p = ra_pad_pos.get(pad)
                    if p:
                        faces[p] = native
                        if e.get("labels", {}).get(native):
                            labels[p] = e["labels"][native]
                nbtn = int(e.get("mame_buttons") or 0) or max([int(c.get("buttons") or 0) for c in mctl.get(rom, {}).get("controls", [])] or [0])
                for i in range(1, nbtn + 1):   # arcade buttons nobody labelled yet
                    p = next((pp for pp, nat in faces.items() if nat == str(i)), None)
                    if p and p not in labels:
                        labels[p] = f"Button {i}"
                if not labels and not nbtn:   # no per-game labels: show the console's own button names
                    grid = {pp for row in pnl["rows"] for pp in row}
                    labels = {pp: nat for pp, nat in faces.items() if pp in grid and not nat.isdigit()}
                hot, hot_name, note2 = ra_hot, cp["buttons"].get("select", "SELECT"), pause_note
            else:    # port / standalone emulator: labels keyed by ES input names
                for name, lab in e.get("labels", {}).items():
                    p = es_pos.get(name)
                    if p:
                        labels[p] = lab
                        faces[p] = name.upper() if len(name) <= 2 else ""
                hot, hot_name, note2 = (evh or []), "SELECT", ""
                game_above = {es_pos[nm]: nm.upper() for nm in ("start", "select") if es_pos.get(nm)}
            game = {"title": clean_name(g.get("name") or rom), "year": (g.get("releasedate") or "")[:4], "players": g.get("players") or "",
                    "labels": labels, "faces": faces, "stick": e.get("stick", ""), "note": e.get("note", ""),
                    "hotkeys": hot, "hotkey_name": hot_name, "above_names": game_above, "system_label": (cp or {}).get("label", ""), "menu_note": note2}
            game_card(ctx, game).save(f"{a.out}/{system}/{rom}.png", optimize=True)
            art = g.get("image") or ""
            if art.startswith("./"):
                art = f"/userdata/roms/{system}/" + art[2:]
            browse_card(ctx, game, art).save(f"{a.out}/{system}/{rom}.browse.png", optimize=True)
            n += 1
            if not e:
                missing.append(f"{system}/{rom}")
        total += n
        kind = "profile" if cp else ("keymap" if evh is not None else "none")
        print(f"{system:14s} {emu.get('emulator', '?'):12s} {core:14s} {kind:8s} {n} cards")
    menu_card(ctx).save(f"{a.out}/_default.png")
    print(f"rendered {total} games at {size[0]}x{size[1]}")
    if missing:
        print("no label data:", ", ".join(missing))


if __name__ == "__main__":
    main()
