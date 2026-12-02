"""Create the three requested accounts and private, individual onboarding files.

The output must be a new directory outside the checkout. Never export prior keys.
"""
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
MEMBERS = ("ysi", "cjs", "yhs")


def provision(dest):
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
        """, (list(MEMBERS), list(MEMBERS))).fetchone()
        if collisions:
            raise RuntimeError("An account already exists. No keys were read or changed.")
        conn.execute((ROOT / "server/migrations/005_pilot_realtime.sql").read_text("utf-8"))
        for name in MEMBERS:
            key = "mk_" + secrets.token_hex(32)
            conn.execute("INSERT INTO users (user_id,user_name,api_key) VALUES (%s,%s,%s)",
                         (name, name, key))
            conn.execute("INSERT INTO pilot_realtime_grants (user_id) VALUES (%s)", (name,))
            path = dest / f"{name}.json"
            with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600),
                           "w", encoding="utf-8") as f:
                json.dump(dict(user_id=name, api_key=key, server_url="https://api.mindmate.cloud"), f)
                f.flush()
                os.fsync(f.fileno())
    print("Provisioned: " + ", ".join(MEMBERS))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("private_directory", type=Path)
    provision(parser.parse_args().private_directory)
