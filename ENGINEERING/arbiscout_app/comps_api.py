#!/usr/bin/env python3
"""CompsAPI eBay sold-sales client and normalizer."""
from __future__ import annotations
import hashlib
import json
import os
import ssl
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

try:
    import certifi
    SSL_CONTEXT = ssl.create_default_context(cafile=certifi.where())
except ImportError:
    SSL_CONTEXT = ssl.create_default_context()

import ebay_comparison as ebay

ROOT = Path(__file__).resolve().parent
DEFAULT_BASE = "https://api.compsapi.com"
DEFAULT_DAYS = 30
DEFAULT_SIZE = 240


def load_env(path=ROOT / ".env"):
    if not Path(path).is_file():
        return
    for raw in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key.startswith("export "):
            key = key[7:].strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ.setdefault(key, value)


def env(*names):
    for name in names:
        value = os.environ.get(name)
        if value:
            return value.strip()
    return ""


def normalize_condition(value, title=""):
    text = (value or "").strip().lower().replace(" ", "_").replace("-", "_")
    mapping = {
        "new": "NEW", "brand_new": "NEW",
        "open_box": "OPEN_BOX", "openbox": "OPEN_BOX",
        "refurbished": "REFURBISHED", "renewed": "REFURBISHED",
        "used": "USED", "pre_owned": "USED", "preowned": "USED",
        "parts": "PARTS", "for_parts": "PARTS",
    }
    return mapping.get(text) or ebay.condition_from_text(title)


def cache_key(query, condition):
    condition = None if condition in (None, "all") else condition
    raw = json.dumps({"q": query, "condition": condition,
                      "days": DEFAULT_DAYS, "size": DEFAULT_SIZE},
                     sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def request_sold(base_url, api_key, query, condition=None, days=DEFAULT_DAYS,
                 size=DEFAULT_SIZE, timeout=60):
    params = {"q": query[:300], "days": days, "size": size}
    if condition:
        params["condition"] = condition
    url = base_url.rstrip("/") + "/v1/sold?" + urlencode(params)
    request = Request(url, headers={
        "Authorization": "Bearer " + api_key,
        "X-API-Key": api_key,
        "User-Agent": "ArbiScoutLocal/0.1",
        "Accept": "application/json",
    })
    try:
        with urlopen(request, timeout=timeout, context=SSL_CONTEXT) as response:
            data = response.read(8_000_001)
            if len(data) > 8_000_000:
                raise RuntimeError("CompsAPI response larger than safe maximum")
            return json.loads(data.decode("utf-8", errors="replace"))
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        raise RuntimeError(f"CompsAPI HTTP {exc.code}: {detail}") from exc
    except URLError as exc:
        raise RuntimeError("CompsAPI connection failed: " + str(exc)[:200]) from exc


def observations_from_payload(payload, query_url, forced_condition=None):
    items = payload.get("items") or []
    rows = []
    for item in items:
        if not isinstance(item, dict):
            continue
        item_id = str(item.get("item_id") or "")
        title = item.get("title") or ""
        price = item.get("price")
        sold_at = item.get("last_sold")
        url = item.get("url") or ""
        if not item_id or not title or price is None or not sold_at:
            continue
        condition = forced_condition or normalize_condition(item.get("condition"), title)
        rows.append({
            "item_id": item_id,
            "title": title,
            "item_url": url,
            "sold_at": sold_at,
            "displayed_price": round(float(price), 2),
            "paid_price": round(float(price), 2),
            "price_status": "COMP_API_SOLD",
            "date_status": "KNOWN",
            "condition": condition,
            "condition_text": str(item.get("condition") or "")[:160],
            "source_url": query_url,
            "api_source": "CompsAPI",
        })
    return rows


def fetch_candidate(product, cache_path=None, api_key=None, base_url=None,
                    days=DEFAULT_DAYS, size=DEFAULT_SIZE, ttl=21600,
                    modes=("new", "all")):
    load_env()
    api_key = api_key or env("COMPS_API_KEY")
    base_url = base_url or env("COMPS_API_URL", "COMPS_API_BASE_URL") or DEFAULT_BASE
    if not api_key:
        raise RuntimeError("Missing COMPS_API_KEY in .env or the environment.")
    query = (product.get("ebay_query") or product.get("title") or "").strip()
    mode_set = {str(mode).lower() for mode in (modes or [])}
    if not query or not mode_set:
        return [], {"query": query, "new_count": 0, "all_count": 0,
                    "returned": 0, "truncated": False, "modes": sorted(mode_set)}
    cache = {}
    if cache_path:
        try:
            cache = json.loads(Path(cache_path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            cache = {}
    now = time.time()
    new_key = cache_key(query, "new")
    all_key = cache_key(query, None)
    cached_new = cache.get(new_key)
    cached_all = cache.get(all_key)
    def fetch_mode(mode):
        key = cache_key(query, mode)
        cached = cache.get(key)
        if cached and now - cached.get("ts", 0) < ttl:
            return cached.get("data") or {}
        data = request_sold(base_url, api_key, query, mode, days, size)
        cache[key] = {"ts": now, "data": data}
        return data
    new_payload = fetch_mode("new") if "new" in mode_set else {}
    all_payload = fetch_mode("all") if "all" in mode_set else {}
    if any(mode in mode_set for mode in ("new", "all")):
        if cache_path:
            Path(cache_path).parent.mkdir(parents=True, exist_ok=True)
            Path(cache_path).write_text(json.dumps(cache, indent=2, ensure_ascii=False) + "\n",
                                        encoding="utf-8")
    new_rows = observations_from_payload(new_payload, f"{base_url}/v1/sold?q={query}", "NEW") if new_payload else []
    new_ids = {row["item_id"] for row in new_rows}
    all_rows = observations_from_payload(all_payload, f"{base_url}/v1/sold?q={query}") if all_payload else []
    if mode_set == {"new"}:
        observations = new_rows
    elif mode_set == {"all"}:
        observations = all_rows
    else:
        by_id = {}
        for row in all_rows:
            if row["item_id"] in new_ids:
                row["condition"] = "NEW"
            by_id[row["item_id"]] = row
        for row in new_rows:
            by_id[row["item_id"]] = row
        observations = list(by_id.values())
    return observations, {
        "query": query,
        "new_count": int(new_payload.get("count") or len(new_rows)) if new_payload else 0,
        "all_count": int(all_payload.get("count") or len(all_rows)) if all_payload else 0,
        "returned": len(observations),
        "truncated": bool(all_payload.get("next_page") or new_payload.get("next_page")),
        "modes": sorted(mode_set),
    }


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description="Fetch CompsAPI sold listings into observations JSON")
    parser.add_argument("--query", required=True)
    parser.add_argument("--output")
    args = parser.parse_args(argv)
    rows, meta = fetch_candidate({"title": args.query, "ebay_query": args.query})
    payload = {"observations": rows, "meta": meta}
    if args.output:
        Path(args.output).write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
                                     encoding="utf-8")
    else:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
