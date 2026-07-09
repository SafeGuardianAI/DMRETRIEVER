"""One-off live test of the Meta Graph API token in .streamlit/secrets.toml.

Checks, in order:
  1. /me           — token identity (user vs system user vs page)
  2. /debug_token  — validity, expiry, granted scopes
  3. /me/accounts  — Pages the token manages (pages_show_list)
  4. /{page}/posts — public-Page read (Page Public Content Access boundary)
  5. /{group}/feed — Groups API read (expected to fail for new apps)

Run: python scripts/test_meta_api.py
"""
from __future__ import annotations

import sys
import tomllib
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
GRAPH = "https://graph.facebook.com/v25.0"

with open(ROOT / ".streamlit" / "secrets.toml", "rb") as f:
    TOKEN = tomllib.load(f)["META_SYSTEM_USER_TOKEN"]


def call(path: str, label: str, **params) -> dict:
    params.setdefault("access_token", TOKEN)
    r = requests.get(f"{GRAPH}/{path}", params=params, timeout=30)
    try:
        body = r.json()
    except ValueError:
        body = {"raw": r.text[:300]}
    err = body.get("error")
    if err:
        print(f"[{label}] HTTP {r.status_code} — code={err.get('code')} "
              f"subcode={err.get('error_subcode')}\n    {err.get('message', '')[:250]}")
    else:
        print(f"[{label}] HTTP {r.status_code} — OK")
    return body


print("=" * 70)
me = call("me", "1. /me identity", fields="id,name")
if "error" not in me:
    print(f"    id={me.get('id')} name={me.get('name')!r}")

print("-" * 70)
dbg = call("debug_token", "2. /debug_token", input_token=TOKEN)
d = dbg.get("data", {})
if d:
    import datetime as dt
    exp = d.get("expires_at")
    exp_s = (dt.datetime.fromtimestamp(exp).isoformat() if exp else "never/unknown")
    print(f"    valid={d.get('is_valid')} type={d.get('type')} "
          f"app_id={d.get('app_id')}")
    print(f"    expires_at={exp_s}  data_access_expires_at="
          f"{dt.datetime.fromtimestamp(d['data_access_expires_at']).isoformat() if d.get('data_access_expires_at') else '?'}")
    print(f"    scopes={d.get('scopes')}")
    gran = d.get("granular_scopes")
    if gran:
        print(f"    granular={gran}")

print("-" * 70)
acc = call("me/accounts", "3. /me/accounts (managed Pages)",
           fields="id,name,username", limit=25)
pages = acc.get("data", [])
for p in pages:
    print(f"    page: {p.get('name')!r} id={p.get('id')} "
          f"username={p.get('username')}")
if "error" not in acc and not pages:
    print("    (token manages no Pages)")

print("-" * 70)
# 4. Public-Page read: a managed page if any, else known BD public pages.
targets = [p["id"] for p in pages[:1]] or ["DailyStarNews", "bdrcs1"]
for t in targets:
    body = call(f"{t}/posts", f"4. /{t}/posts (page feed)",
                fields="id,message,created_time,permalink_url,place",
                limit=3)
    for post in body.get("data", [])[:3]:
        msg = (post.get("message") or "")[:80].replace("\n", " ")
        print(f"    {post.get('created_time')}  {msg!r}")
    if "error" not in body and not body.get("data"):
        print("    (no posts returned)")

print("-" * 70)
# 5. Groups API — use a known large public BD group id; any id demonstrates
# whether the app has Groups API access at all (deprecated for new apps).
call("436384927990613/feed", "5. /{group}/feed (Groups API)", limit=3)
print("=" * 70)
