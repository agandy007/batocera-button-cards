#!/bin/sh
# Set (or change) the club admin web page password. Typed hidden; only a salted hash is stored.
mkdir -p /userdata/system/club
printf "New club admin password: "; stty -echo; read -r P1; stty echo; echo
printf "Type it again: "; stty -echo; read -r P2; stty echo; echo
[ -n "$P1" ] && [ "$P1" = "$P2" ] || { echo "Passwords empty or different - nothing changed."; exit 1; }
[ ${#P1} -ge 8 ] || { echo "Use at least 8 characters."; exit 1; }
CLUBPW="$P1" python3 -c '
import hashlib, json, os, secrets
salt = secrets.token_bytes(16); it = 300000
h = hashlib.pbkdf2_hmac("sha256", os.environ["CLUBPW"].encode(), salt, it).hex()
p = "/userdata/system/club/admin.json"
json.dump({"salt": salt.hex(), "iterations": it, "hash": h}, open(p, "w")); os.chmod(p, 0o600)
print("Saved. Sign in at the club admin page.")'
