"""Shared Apify actor runner for scraper-backed sources (twitter, facebook_groups).

Endpoint: https://api.apify.com/v2/acts/{actor_id}/run-sync-get-dataset-items
Docs:     https://docs.apify.com/api/v2#/reference/actors

Auth: APIFY_TOKEN env var, falling back to the token the Apify CLI stores in
~/.apify/auth.json after `apify login`.

Cost caveat: the actors we call are pay-per-result. Keep limits small unless
the run is deliberate. run-sync has a ~300 s server-side ceiling; anything
bigger should move to the async run + poll endpoints.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from ._http import shared_session

_API_BASE = "https://api.apify.com/v2"


def resolve_token(explicit: Optional[str] = None) -> str:
    if explicit:
        return explicit
    env = os.environ.get("APIFY_TOKEN")
    if env:
        return env
    auth_file = Path.home() / ".apify" / "auth.json"
    if auth_file.is_file():
        try:
            token = json.loads(auth_file.read_text(encoding="utf-8")).get("token")
            if token:
                return token
        except (ValueError, OSError):
            pass
    raise RuntimeError(
        "No Apify token found. Set APIFY_TOKEN or run `apify login` "
        "(token page: https://console.apify.com/settings/integrations)."
    )


def run_actor_sync(
    actor_id: str,
    run_input: Dict[str, Any],
    *,
    token: Optional[str] = None,
    timeout: int = 330,
) -> List[Dict[str, Any]]:
    """Run an actor synchronously and return its dataset items.

    `actor_id` uses the `owner~name` form required in URL paths
    (e.g. "apidojo~tweet-scraper").
    """
    resp = shared_session().post(
        f"{_API_BASE}/acts/{actor_id}/run-sync-get-dataset-items",
        params={"token": resolve_token(token)},
        json=run_input,
        timeout=timeout,
    )
    if resp.status_code == 402:
        raise RuntimeError(f"Apify: payment required for {actor_id} (out of credit?).")
    if resp.status_code == 408:
        raise RuntimeError(
            f"Apify: {actor_id} exceeded the run-sync time ceiling; "
            "reduce the item limit or switch to async run + poll."
        )
    if resp.status_code >= 400:
        raise RuntimeError(
            f"Apify {actor_id} failed HTTP {resp.status_code}: {resp.text[:300]!r}"
        )
    try:
        data = resp.json() if resp.text.strip() else []
    except ValueError as e:
        raise RuntimeError(f"Apify returned non-JSON: {resp.text[:200]!r}") from e
    return data if isinstance(data, list) else []
