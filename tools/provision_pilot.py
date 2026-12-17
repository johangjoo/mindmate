"""Create explicitly named pilot accounts and private onboarding files."""
import argparse
import csv
import json
import os
from pathlib import Path
import secrets
import subprocess

import psycopg
from server.database import DATABASE_URL

ROOT = Path(__file__).resolve().parents[1]



def provision(dest, members, server_url):
    import re
    from urllib.parse import urlsplit
    url = urlsplit(server_url)
    if (url.scheme != "https" or not url.hostname or url.username is not None
            or url.password is not None or url.path not in ("", "/") or url.query
            or url.fragment or "\\" in server_url or any(c.isspace() for c in server_url)):
        raise ValueError("Provide an HTTPS origin for the intended server.")
    if (not members or len(set(members)) != len(members) or
            not all(re.fullmatch(r"[a-z0-9][a-z0-9_-]{1,39}", m) for m in members)):
        raise ValueError("Use unique lowercase account IDs of 2 to 40 characters.")
    dest = dest.resolve()
    if dest.is_relative_to(ROOT):
        raise ValueError("Use a private folder outside the checkout.")
    dest.mkdir(mode=0o700, parents=True, exist_ok=False)
    if os.name == "nt":
        account = subprocess.check_output(["whoami", "/user", "/fo", "csv", "/nh"])
        sid = next(csv.reader([account.decode("ascii", "replace").strip()]))[-1]
        if not sid.startswith("S-1-"):
            raise RuntimeError("Cannot determine owner SID.")
        subprocess.run(["icacls", str(dest), "/inheritance:r", "/grant:r",
                        f"*{sid}:(OI)(CI)F"], check=True, stdout=subprocess.DEVNULL)
    with psycopg.connect(DATABASE_URL) as conn:
        collisions = conn.execute("""
            SELECT 1 FROM users WHERE lower(user_id) = ANY(%s)
                                   OR lower(user_name) = ANY(%s) LIMIT 1
        """, (list(members), list(members))).fetchone()
        if collisions:
            raise RuntimeError("An account already exists. No keys were read or changed.")
        conn.execute((ROOT / "server/migrations/005_pilot_realtime.sql").read_text("utf-8"))
        for name in members:
            key = "mk_" + secrets.token_hex(32)
            conn.execute("INSERT INTO users (user_id,user_name,api_key) VALUES (%s,%s,%s)",
                         (name, name, key))
            conn.execute("INSERT INTO pilot_realtime_grants (user_id) VALUES (%s)", (name,))
            path = dest / f"{name}.json"
            with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600),
                           "w", encoding="utf-8") as f:
                json.dump(dict(user_id=name, api_key=key, server_url=server_url.rstrip("/")), f)
                f.flush()
                os.fsync(f.fileno())
    print("Provisioned: " + ", ".join(members))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("private_directory", type=Path)
    parser.add_argument("--server", required=True)
    parser.add_argument("--member", action="append", required=True)
    args = parser.parse_args()
    provision(args.private_directory, args.member, args.server)
