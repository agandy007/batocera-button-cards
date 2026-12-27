#!/usr/bin/python3
"""Club admin web page for a Batocera cabinet left in a public space.

  python3 clubadmin.py [port]          (default port 8080; run as the 'clubadmin' Batocera service)

Students open http://<cabinet-ip>:8080 on a phone or laptop, sign in with the club password and can:
  * pick the games shown in kiosk mode ("Club Picks" custom collection)
  * post announcements (meetings, events, news) - shown as the idle slideshow on the main screen and,
    while idle, on the small second screen (button-card viewer)
  * upload background music, boot videos, idle videos and themes; choose the theme
  * turn kiosk mode on/off and set the unlock code (applied by restarting EmulationStation when no game runs)

Only the Python standard library and Pillow are used. Set the password once with set-password.sh.
"""
import hashlib, hmac, html, json, os, re, secrets, shutil, socket, subprocess, sys, threading, time, urllib.parse, urllib.request
import xml.etree.ElementTree as ET
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8080
HERE = os.path.dirname(os.path.abspath(__file__))
DATA = "/userdata/system/club"
ADMIN = f"{DATA}/admin.json"
ANN = f"{DATA}/announcements.json"
STATE = f"{DATA}/state.json"           # desired kiosk/theme/screensaver settings, applied by apply-settings.sh
UPLOADS = f"{DATA}/uploads"
SLIDES_MAIN = f"{DATA}/slides/main"   # 1920x1080, ES slideshow screensaver
SLIDES_SMALL = f"{DATA}/slides/small" # second screen (size from cardview panel.json)
ATTRACT = f"{DATA}/attract"           # attract mode clips (symlinks + rendered announcement clips), read by ES
CLIPS = f"{DATA}/slide-clips"          # cache of announcement slides rendered to short videos
LOGO = f"{DATA}/logo.png"             # club logo; until one is uploaded, slides and pages show a placeholder box
ROMS = "/userdata/roms"
COLLECTION_NAME = "Club Picks"
COLLECTION = f"/userdata/system/configs/emulationstation/collections/custom-{COLLECTION_NAME}.cfg"
MEDIA = {   # kind -> (folder, allowed extensions, label)
    "music": ("/userdata/music", (".mp3", ".ogg", ".flac", ".wav"), "Background music"),
    "boot": ("/userdata/splash", (".mp4", ".mkv", ".webm", ".avi"), "Boot videos (one plays at power-on)"),
    "idle": (f"{DATA}/videos", (".mp4", ".mkv", ".webm"), "Idle videos (mixed into the idle slideshow)"),
}
THEME_DIRS = ["/usr/share/emulationstation/themes", "/userdata/themes"]
SKIP_EXT = {".xml", ".txt", ".cfg", ".png", ".jpg", ".jpeg", ".mp4", ".pdf", ".md", ".keys", ".srm", ".state", ".sav",
            ".dat", ".ini", ".db", ".json", ".log"}
SKIP_DIRS = {"images", "videos", "manuals", "media", "downloaded_images", "downloaded_videos", ".git"}
MAX_UPLOAD = 2 * 1024 ** 3
SESSION_HOURS = 12
FONT = "/usr/share/fonts/dejavu/DejaVuSans.ttf"
FONT_B = "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf"
for d in (DATA, UPLOADS, SLIDES_MAIN, SLIDES_SMALL, MEDIA["idle"][0]):
    os.makedirs(d, exist_ok=True)

sessions = {}            # token -> expiry
fails = {}               # ip -> [timestamps]
attract_lock = threading.Lock()
lock = threading.Lock()


# ---------- small helpers ----------
def load(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, indent=1, ensure_ascii=False)
    os.replace(tmp, path)


def safe_name(name):
    name = os.path.basename(name.replace("\\", "/"))
    name = re.sub(r"[^\w .()+-]", "_", name).strip(" .")
    return name[:120] or "file"


def check_password(pw):
    a = load(ADMIN, None)
    if not a:
        return False
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(a["salt"]), a["iterations"]).hex()
    return hmac.compare_digest(h, a["hash"])


def es_api(path):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:1234{path}", timeout=5) as r:
            return r.read().decode("utf-8", "replace")
    except Exception:
        return ""


def game_running():
    return subprocess.run(["pgrep", "-f", "emulatorlauncher -"], capture_output=True).returncode == 0


def scraping():
    """True while EmulationStation's scraper is downloading (new media in the last 2 minutes).
    A reload during a scrape makes ES ask on screen whether to stop the scraper."""
    r = subprocess.run(["find", ROMS, "-newermt", "-2 minutes", "-type", "f", "(", "-name", "*.png", "-o", "-name", "*.jpg",
                        "-o", "-name", "*.mp4", ")", "-print", "-quit"], capture_output=True, text=True)
    return bool(r.stdout.strip())


def logo_html():
    return '<img class=logo src="/logo.png" alt="">' if os.path.exists(LOGO) else '<div class="logo ph">CLUB LOGO</div>'


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "this cabinet"
    finally:
        s.close()


# ---------- games ----------
_games_cache = {"t": 0, "v": []}


def all_games():
    """[{system, path, title}] for every ROM, titles from gamelist.xml or the MAME list."""
    if time.time() - _games_cache["t"] < 300:
        return _games_cache["v"]
    mame = load("/userdata/system/cardview/mame2003plus-controls.json", {})
    out = []
    for system in sorted(os.listdir(ROMS)):
        sdir = os.path.join(ROMS, system)
        if not os.path.isdir(sdir):
            continue
        names = {}
        gl = os.path.join(sdir, "gamelist.xml")
        if os.path.exists(gl):
            try:
                for g in ET.parse(gl).getroot().iter("game"):
                    p, n = g.findtext("path") or "", g.findtext("name") or ""
                    if p and n:
                        names[os.path.normpath(os.path.join(sdir, p))] = n
            except ET.ParseError:
                pass
        for root, dirs, files in os.walk(sdir):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
            for fn in files:
                ext = os.path.splitext(fn)[1].lower()
                if fn.startswith((".", "_")) or ext in SKIP_EXT:
                    continue
                path = os.path.join(root, fn)
                stem = os.path.splitext(fn)[0]
                title = names.get(os.path.normpath(path))
                if not title and system in ("mame", "fbneo", "neogeo"):
                    m = mame.get(stem)
                    if m and not any(int(c.get("buttons") or 0) for c in m.get("controls", [])) and not m.get("players"):
                        continue   # BIOS / device sets
                    title = (m or {}).get("desc")
                out.append({"system": system, "path": path, "title": title or stem})
    out.sort(key=lambda g: (g["title"].lower(), g["system"]))
    _games_cache.update(t=time.time(), v=out)
    return out


def picks():
    try:
        with open(COLLECTION) as f:
            return [l.strip() for l in f if l.strip()]
    except OSError:
        return []


def save_picks(paths):
    os.makedirs(os.path.dirname(COLLECTION), exist_ok=True)
    valid = {g["path"] for g in all_games()}
    keep = [p for p in dict.fromkeys(paths) if p in valid]
    with open(COLLECTION + ".tmp", "w") as f:
        f.write("".join(p + "\n" for p in keep))
    os.replace(COLLECTION + ".tmp", COLLECTION)
    return keep


# ---------- announcements ----------
def ann_list():
    return load(ANN, [])


def active(a, now=None):
    now = now or time.strftime("%Y-%m-%dT%H:%M")
    return (not a.get("start") or a["start"] <= now) and (not a.get("end") or now <= a["end"])


def small_size():
    p = load("/userdata/system/cardview/panel.json", {})
    sc = p.get("screen", {})
    return int(sc.get("width") or 1024), int(sc.get("height") or 600)


def wrap(draw, text, font, width):
    lines = []
    for para in text.splitlines() or [""]:
        words, line = para.split(), ""
        for w in words:
            t = (line + " " + w).strip()
            if draw.textlength(t, font=font) <= width:
                line = t
            else:
                if line:
                    lines.append(line)
                line = w
        lines.append(line)
    return lines


def nice_when(a):
    w = a.get("when") or ""
    try:
        t = time.strptime(w, "%Y-%m-%dT%H:%M")
        return time.strftime("%a %b %-d · %-I:%M %p", t)
    except ValueError:
        return w


KIND_COLOR = {"meeting": (30, 136, 229), "event": (229, 57, 53), "news": (67, 160, 71)}


def render_slide(a, W, H, path):
    from PIL import Image, ImageDraw, ImageFont, ImageOps
    s = W / 1920
    accent = KIND_COLOR.get(a.get("kind"), (255, 179, 0))
    img = Image.new("RGB", (W, H), (14, 14, 20))
    d = ImageDraw.Draw(img)
    for y in range(H):   # soft vertical gradient
        k = y / H
        d.line([(0, y), (W, y)], fill=(int(14 + 18 * k), int(14 + 10 * k), int(24 + 30 * k)))
    d.rectangle([0, 0, W, int(14 * s)], fill=accent)
    f = lambda size, bold=False: ImageFont.truetype(FONT_B if bold else FONT, max(10, int(size * s)))
    pad = int(90 * s)
    textw = W - 2 * pad
    pic = None
    if a.get("image") and os.path.exists(os.path.join(UPLOADS, a["image"])):
        try:
            pic = ImageOps.exif_transpose(Image.open(os.path.join(UPLOADS, a["image"]))).convert("RGB")
            pw = int(W * 0.38)
            pic.thumbnail((pw, H - pad - int(240 * s)))
            img.paste(pic, (W - pad - pic.width, pad))
            textw = W - 3 * pad - pic.width
        except Exception:
            pic = None
    y = int(80 * s)
    d.text((pad, y), "VIBE CODING CLUB" + ("  ·  " + a["kind"].upper() if a.get("kind") else ""), font=f(34, True), fill=accent)
    y += int(80 * s)
    for line in wrap(d, a.get("title", ""), f(92, True), textw)[:3]:
        d.text((pad, y), line, font=f(92, True), fill=(255, 255, 255)); y += int(110 * s)
    y += int(20 * s)
    meta = " · ".join(x for x in (nice_when(a), a.get("where", "")) if x)
    if meta:
        for line in wrap(d, meta, f(48, True), textw)[:2]:
            d.text((pad, y), line, font=f(48, True), fill=(255, 214, 102)); y += int(64 * s)
        y += int(24 * s)
    for line in wrap(d, a.get("body", ""), f(44), textw):
        if y > H - int(140 * s):
            break
        d.text((pad, y), line, font=f(44), fill=(220, 220, 230)); y += int(58 * s)
    d.text((pad, H - int(90 * s)), "Press any button to play", font=f(34), fill=(150, 150, 170))
    draw_logo(img, d, (W - pad - int(360 * s), H - int(170 * s), W - pad, H - int(40 * s)), f)
    img.save(path, optimize=True)


def draw_logo(img, d, box, f):
    """Club logo in the bottom-right slot, or a dashed placeholder until a logo is uploaded."""
    from PIL import Image
    x0, y0, x1, y1 = box
    if os.path.exists(LOGO):
        try:
            logo = Image.open(LOGO).convert("RGBA")
            logo.thumbnail((x1 - x0, y1 - y0))
            img.paste(logo, (x1 - logo.width, y0 + (y1 - y0 - logo.height) // 2), logo)
            return
        except Exception:
            pass
    dash, col = max(4, (y1 - y0) // 10), (110, 110, 135)
    for x in range(x0, x1, dash * 2):
        d.line([(x, y0), (min(x + dash, x1), y0)], fill=col, width=2); d.line([(x, y1), (min(x + dash, x1), y1)], fill=col, width=2)
    for y in range(y0, y1, dash * 2):
        d.line([(x0, y), (x0, min(y + dash, y1))], fill=col, width=2); d.line([(x1, y), (x1, min(y + dash, y1))], fill=col, width=2)
    font = f(30, True)
    tw = d.textlength("CLUB LOGO", font=font)
    d.text((x0 + (x1 - x0 - tw) / 2, y0 + (y1 - y0) / 2 - font.size * 0.6), "CLUB LOGO", font=font, fill=col)


def welcome(W, H, path):
    render_slide({"title": "Welcome! Grab a stick and play.",
                  "body": "Club Picks are ready to go. Insert coin = side button, start = Player 1.\n"
                          "Exit a game: hold the side coin button and press Player 1.", "kind": ""}, W, H, path)


def rebuild_slides():
    with lock:
        items = [a for a in ann_list() if active(a)]
        sw, sh = small_size()
        for d in (SLIDES_MAIN, SLIDES_SMALL):
            for fn in os.listdir(d):
                os.remove(os.path.join(d, fn))
        welcome(1920, 1080, f"{SLIDES_MAIN}/000-welcome.png")
        welcome(sw, sh, f"{SLIDES_SMALL}/000-welcome.png")
        for i, a in enumerate(sorted(items, key=lambda a: a.get("when") or "9999"), 1):
            render_slide(a, 1920, 1080, f"{SLIDES_MAIN}/{i:03d}-{a['id']}.png")
            render_slide(a, sw, sh, f"{SLIDES_SMALL}/{i:03d}-{a['id']}.png")
    build_attract()
    return len(items)


def slide_clip(png):
    """Render one announcement slide to a 10 s video (cached by name + size + mtime)."""
    st_ = os.stat(png)
    out = os.path.join(CLIPS, f"{os.path.splitext(os.path.basename(png))[0]}-{st_.st_size}-{int(st_.st_mtime)}.mp4")
    if not os.path.exists(out):
        r = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-loop", "1", "-i", png, "-t", "10", "-r", "25",
                            "-c:v", "libx264", "-tune", "stillimage", "-pix_fmt", "yuv420p", out + ".part.mp4"], capture_output=True)
        if r.returncode:
            print("slide clip:", r.stderr.decode()[-300:], flush=True)
            return None
        os.replace(out + ".part.mp4", out)
    return out


def build_attract():
    """Fill the attract folder: Club Picks game videos, club-uploaded videos and announcement clips.
    Club items are repeated so they make up at least about a third of what plays."""
    with attract_lock:
        s = state()
        games, club = [], []
        if s["attract_games"]:
            for p in picks():
                sysdir, fn = os.path.split(p)
                v = os.path.join(sysdir, "videos", os.path.splitext(fn)[0] + "-video.mp4")
                if os.path.exists(v):
                    games.append(v)
        if s["attract_club"]:
            d = MEDIA["idle"][0]
            club += [os.path.join(d, f) for f in sorted(os.listdir(d)) if f.lower().endswith(MEDIA["idle"][1])]
        if s["attract_slides"] or not (games or club):   # announcements are the fallback: an empty folder shows black
            os.makedirs(CLIPS, exist_ok=True)
            used = set()
            for f in sorted(os.listdir(SLIDES_MAIN)):
                c = slide_clip(os.path.join(SLIDES_MAIN, f))
                if c:
                    club.append(c); used.add(os.path.basename(c))
            for f in os.listdir(CLIPS):
                if f not in used:
                    os.remove(os.path.join(CLIPS, f))
        reps = max(1, -(-len(games) // (2 * len(club)))) if club else 0
        want = {f"g-{os.path.basename(v)}": v for v in games}
        for r in range(reps):
            for v in club:
                want[f"c{r}-{os.path.basename(v)}"] = v
        os.makedirs(ATTRACT, exist_ok=True)
        # ES ignores symlinks here, so use hard links (a copy where the file is on another filesystem)
        for f in os.listdir(ATTRACT):
            p = os.path.join(ATTRACT, f)
            t = want.get(f)
            if not t or os.path.islink(p) or os.path.getsize(p) != os.path.getsize(t):
                os.remove(p)
        for name, target in want.items():
            p = os.path.join(ATTRACT, name)
            if not os.path.exists(p):
                try:
                    os.link(target, p)
                except OSError:
                    shutil.copy2(target, p + ".part"); os.replace(p + ".part", p)
        return {"games": len(games), "club": len(club), "total": len(want)}


def kick_attract():
    threading.Thread(target=build_attract, daemon=True).start()


def attract_counts():
    try:
        names = os.listdir(ATTRACT)
    except OSError:
        return {"games": 0, "club": 0}
    return {"games": sum(n.startswith("g-") for n in names), "club": len({n.split("-", 1)[1] for n in names if n.startswith("c")})}


def slide_refresher():
    last = None
    while True:
        key = (time.strftime("%Y-%m-%dT%H:%M")[:15], os.path.getmtime(ANN) if os.path.exists(ANN) else 0)
        if key != last:      # every 10 minutes (start/end times) or when announcements change
            try:
                rebuild_slides()
            except Exception as e:
                print("slides:", e, flush=True)
            last = key
        time.sleep(30)


# ---------- settings (applied by apply-settings.sh, which restarts EmulationStation) ----------
DEFAULT_STATE = {"kiosk": False, "passkey": "uuddlrlrba", "theme": "", "idle_minutes": 3, "bgmusic": True,
                 "attract_games": True, "attract_club": True, "attract_slides": True, "attract_sound": False}


def state():
    s = dict(DEFAULT_STATE)
    s.update(load(STATE, {}))
    return s


def themes():
    out = []
    for d in THEME_DIRS:
        if os.path.isdir(d):
            out += [n for n in sorted(os.listdir(d)) if os.path.isdir(os.path.join(d, n))]
    return out


def current_theme():
    try:
        r = ET.parse("/userdata/system/configs/emulationstation/es_settings.cfg").getroot()
        for e in r:
            if e.get("name") == "ThemeSet":
                return e.get("value")
    except Exception:
        pass
    return ""


# ---------- web ----------
PAGE = open(os.path.join(HERE, "clubadmin.html"), encoding="utf-8").read()
LOGIN = """<!doctype html><meta name=viewport content="width=device-width,initial-scale=1"><title>Club admin</title>
<style>body{font:16px system-ui;background:#0e0e14;color:#eee;display:grid;place-items:center;height:100vh;margin:0}
form{background:#1b1b26;padding:28px;border-radius:14px;width:min(320px,90vw)}input,button{width:100%;box-sizing:border-box;
padding:12px;margin-top:12px;border-radius:8px;border:1px solid #444;background:#111;color:#eee;font-size:16px}
button{background:#ffb300;color:#000;border:0;font-weight:700}p{color:#f77}
.logo{display:block;margin:0 auto 6px;max-width:180px;max-height:90px}.logo.ph{border:2px dashed #666;color:#888;width:180px;height:70px;
display:grid;place-items:center;font-weight:700;font-size:13px;border-radius:8px}</style>
<form method=post action=/login>{logo}<h2>Vibe Coding Club</h2>{msg}<input type=password name=pw placeholder="Club password" autofocus>
<button>Sign in</button></form>"""


class H(BaseHTTPRequestHandler):
    server_version = "clubadmin"

    def log_message(self, fmt, *a):
        pass

    # --- auth ---
    def token(self):
        for part in self.headers.get("Cookie", "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "club" and sessions.get(v, 0) > time.time():
                return v
        return None

    def csrf_ok(self, tok):
        exp = hmac.new(tok.encode(), b"csrf", "sha256").hexdigest()
        return hmac.compare_digest(self.headers.get("X-CSRF", ""), exp)

    def send(self, code, body, ctype="text/html; charset=utf-8", extra=()):
        b = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'")
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(b)

    def json(self, obj, code=200):
        self.send(code, json.dumps(obj, ensure_ascii=False), "application/json")

    def body(self, limit=1_000_000):
        n = int(self.headers.get("Content-Length") or 0)
        if n > limit:
            raise ValueError("too large")
        return self.rfile.read(n)

    # --- routes ---
    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        tok = self.token()
        if u.path == "/logo.png":     # public: shown on the sign-in page
            return self.send(200, open(LOGO, "rb").read(), "image/png") if os.path.exists(LOGO) else self.send(404, "no logo")
        if u.path == "/login" or (not tok and u.path == "/"):
            return self.send(200, LOGIN.replace("{logo}", logo_html()).replace("{msg}", "" if load(ADMIN, None) else "<p>No password set yet - run set-password.sh on the cabinet.</p>"))
        if not tok:
            return self.send(401, "sign in first") if u.path.startswith("/api/") else self.send(302, "", extra=[("Location", "/login")])
        if u.path == "/":
            csrf = hmac.new(tok.encode(), b"csrf", "sha256").hexdigest()
            return self.send(200, PAGE.replace("__CSRF__", csrf))
        if u.path == "/api/status":
            rg = es_api("/runningGame")
            try:
                rg = json.loads(rg).get("name", "") if rg.strip().startswith("{") else ""
            except ValueError:
                rg = ""
            s = state()
            return self.json({"ip": lan_ip(), "playing": rg, "state": s, "themes": themes(), "theme_now": current_theme(),
                              "picks": len(picks()), "logo": os.path.exists(LOGO), "attract": attract_counts(), "applying": os.path.exists(f"{DATA}/applying"),
                              "applied": load(f"{DATA}/applied.json", {}), "pending": s != load(f"{DATA}/applied.json", {}).get("state")})
        if u.path == "/api/games":
            p = set(picks())
            return self.json([dict(g, pick=g["path"] in p) for g in all_games()])
        if u.path == "/api/announcements":
            return self.json([dict(a, active=active(a)) for a in ann_list()])
        if u.path == "/api/media":
            out = {}
            for k, (d, exts, label) in MEDIA.items():
                files = sorted(f for f in os.listdir(d) if f.lower().endswith(exts)) if os.path.isdir(d) else []
                out[k] = {"label": label, "exts": exts, "files": [{"name": f, "mb": round(os.path.getsize(os.path.join(d, f)) / 1e6, 1)} for f in files]}
            return self.json(out)
        if u.path.startswith("/slide/"):
            fn = os.path.basename(urllib.parse.unquote(u.path))
            p = os.path.join(SLIDES_MAIN, fn)
            if os.path.isfile(p):
                return self.send(200, open(p, "rb").read(), "image/png")
            return self.send(404, "no")
        if u.path == "/api/slides":
            return self.json(sorted(os.listdir(SLIDES_MAIN)))
        self.send(404, "not found")

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        ip = self.client_address[0]
        if u.path == "/login":
            recent = [t for t in fails.get(ip, []) if t > time.time() - 600]
            if len(recent) >= 8:
                return self.send(429, LOGIN.replace("{logo}", logo_html()).replace("{msg}", "<p>Too many tries - wait 10 minutes.</p>"))
            pw = urllib.parse.parse_qs(self.body(10_000).decode()).get("pw", [""])[0]
            if check_password(pw):
                t = secrets.token_urlsafe(32)
                sessions[t] = time.time() + SESSION_HOURS * 3600
                fails.pop(ip, None)
                return self.send(302, "", extra=[("Location", "/"), ("Set-Cookie", f"club={t}; HttpOnly; SameSite=Strict; Path=/; Max-Age={SESSION_HOURS * 3600}")])
            fails[ip] = recent + [time.time()]
            time.sleep(1.5)
            return self.send(401, LOGIN.replace("{logo}", logo_html()).replace("{msg}", "<p>Wrong password.</p>"))
        tok = self.token()
        if not tok or not self.csrf_ok(tok):
            return self.send(401, "sign in first")
        try:
            if u.path == "/api/logout":
                sessions.pop(tok, None)
                return self.json({"ok": True})
            if u.path == "/api/upload":       # raw body upload: ?kind=music|boot|idle|image|theme&name=...
                return self.upload(urllib.parse.parse_qs(u.query))
            data = json.loads(self.body() or b"{}")
            if u.path == "/api/picks":
                keep = save_picks(data.get("paths", []))
                kick_attract()
                if not game_running() and not scraping():
                    es_api("/reloadgames")   # ES re-reads gamelists and collections (a few seconds)
                    return self.json({"ok": True, "count": len(keep), "note": "Saved - the cabinet list is updating now."})
                return self.json({"ok": True, "count": len(keep), "note": "Saved - shows after the next menu restart (press Apply when nobody is playing and no scrape is running)."})
            if u.path == "/api/announcement":
                items = ann_list()
                a = {k: str(data.get(k, ""))[:2000] for k in ("title", "kind", "when", "where", "body", "start", "end", "image")}
                if not a["title"].strip():
                    return self.json({"error": "A title is needed."}, 400)
                a["image"] = safe_name(a["image"]) if a["image"] else ""
                a["id"] = data.get("id") or secrets.token_hex(4)
                a["updated"] = time.strftime("%Y-%m-%dT%H:%M")
                items = [x for x in items if x["id"] != a["id"]] + [a]
                save(ANN, items)
                n = rebuild_slides()
                return self.json({"ok": True, "active": n})
            if u.path == "/api/announcement/delete":
                save(ANN, [x for x in ann_list() if x["id"] != data.get("id")])
                rebuild_slides()
                return self.json({"ok": True})
            if u.path == "/api/logo/delete":
                if os.path.exists(LOGO):
                    os.remove(LOGO)
                threading.Thread(target=rebuild_slides, daemon=True).start()
                return self.json({"ok": True})
            if u.path == "/api/media/delete":
                kind, name = data.get("kind"), safe_name(data.get("name", ""))
                if kind in MEDIA:
                    p = os.path.join(MEDIA[kind][0], name)
                    if os.path.isfile(p):
                        os.remove(p)
                kick_attract()
                return self.json({"ok": True})
            if u.path == "/api/state":
                s = state()
                if "kiosk" in data: s["kiosk"] = bool(data["kiosk"])
                if "bgmusic" in data: s["bgmusic"] = bool(data["bgmusic"])
                for k in ("attract_games", "attract_club", "attract_slides", "attract_sound"):
                    if k in data: s[k] = bool(data[k])
                if "idle_minutes" in data: s["idle_minutes"] = max(1, min(60, int(data["idle_minutes"])))
                if "theme" in data and data["theme"] in themes() + [""]: s["theme"] = data["theme"]
                if "passkey" in data:
                    pk = str(data["passkey"]).lower()
                    if not re.fullmatch(r"[udlrabxy]{6,16}", pk):
                        return self.json({"error": "Unlock code: 6-16 of u d l r a b x y"}, 400)
                    s["passkey"] = pk
                save(STATE, s)
                threading.Thread(target=build_attract, daemon=True).start()
                return self.json({"ok": True, "state": s})
            if u.path == "/api/apply":
                if game_running():
                    return self.json({"error": "A game is being played - try again when it ends (or use 'Exit game')."}, 409)
                subprocess.Popen(["/bin/sh", os.path.join(HERE, "apply-settings.sh")], start_new_session=True,
                                 stdout=open(f"{DATA}/apply.log", "w"), stderr=subprocess.STDOUT)
                return self.json({"ok": True, "note": "Applying - the cabinet menu restarts in about 30 seconds."})
            if u.path == "/api/exitgame":
                es_api("/emukill")
                return self.json({"ok": True})
            return self.json({"error": "unknown"}, 404)
        except (ValueError, KeyError) as e:
            return self.json({"error": str(e)}, 400)

    def upload(self, q):
        kind = (q.get("kind") or [""])[0]
        name = safe_name((q.get("name") or [""])[0])
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0 or n > MAX_UPLOAD:
            return self.json({"error": "file too large or empty"}, 400)
        ext = os.path.splitext(name)[1].lower()
        if kind in MEDIA:
            folder, exts, _ = MEDIA[kind]
            if ext not in exts:
                return self.json({"error": f"use {', '.join(exts)}"}, 400)
        elif kind == "image":
            folder = UPLOADS
            if ext not in (".png", ".jpg", ".jpeg", ".webp"):
                return self.json({"error": "use .png .jpg .webp"}, 400)
            name = secrets.token_hex(4) + "-" + name
        elif kind == "logo":
            folder = f"{DATA}/tmp"
            if ext not in (".png", ".jpg", ".jpeg", ".webp"):
                return self.json({"error": "use .png (transparent background looks best), .jpg or .webp"}, 400)
        elif kind == "theme":
            folder = f"{DATA}/tmp"
            if ext != ".zip":
                return self.json({"error": "upload the theme as a .zip"}, 400)
        else:
            return self.json({"error": "unknown kind"}, 400)
        os.makedirs(folder, exist_ok=True)
        if shutil.disk_usage(folder).free < n + 500 * 1024 ** 2:
            return self.json({"error": "not enough free space on the cabinet"}, 507)
        dest = os.path.join(folder, name)
        tmp = dest + ".part"
        left = n
        with open(tmp, "wb") as f:
            while left:
                chunk = self.rfile.read(min(1 << 20, left))
                if not chunk:
                    break
                f.write(chunk)
                left -= len(chunk)
        if left:
            os.remove(tmp)
            return self.json({"error": "upload interrupted"}, 400)
        os.replace(tmp, dest)
        if kind == "logo":
            try:
                from PIL import Image
                im = Image.open(dest).convert("RGBA")
                im.thumbnail((1024, 1024))
                im.save(LOGO + ".part", "PNG"); os.replace(LOGO + ".part", LOGO)
            except Exception:
                return self.json({"error": "that file is not a readable picture"}, 400)
            finally:
                os.remove(dest)
            threading.Thread(target=rebuild_slides, daemon=True).start()
            return self.json({"ok": True, "name": "logo.png"})
        if kind == "theme":
            try:
                theme = install_theme(dest)
            finally:
                os.remove(dest)
            return self.json({"ok": True, "theme": theme})
        if kind == "idle":
            kick_attract()
        return self.json({"ok": True, "name": name})


def install_theme(zpath):
    with zipfile.ZipFile(zpath) as z:
        names = z.namelist()
        tx = [n for n in names if n.endswith("theme.xml")]
        if not tx:
            raise ValueError("no theme.xml in the zip - is this an EmulationStation theme?")
        root = min(tx, key=len)[: -len("theme.xml")]       # folder holding the top theme.xml
        theme = safe_name(root.strip("/").split("/")[-1] or os.path.splitext(os.path.basename(zpath))[0]).replace(" ", "-")
        dest = os.path.join("/userdata/themes", theme)
        os.makedirs(dest, exist_ok=True)
        for n in names:
            if not n.startswith(root) or n.endswith("/"):
                continue
            rel = os.path.normpath(n[len(root):])
            if rel.startswith("..") or os.path.isabs(rel):
                continue                                     # zip-slip guard
            out = os.path.join(dest, rel)
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with z.open(n) as src, open(out, "wb") as dst:
                shutil.copyfileobj(src, dst)
    return theme


if __name__ == "__main__":
    threading.Thread(target=slide_refresher, daemon=True).start()
    print(f"club admin on http://{lan_ip()}:{PORT}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
