#!/usr/bin/env python3
"""Local server for the unified catalog, saved items and top-N selection."""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading
import webbrowser

import arbiscout as app
import catalog_ui
import run_test

PAYLOAD = {}
SAVED_ITEMS = []
LOCK = threading.Lock()
OUTPUT = Path("catalog")
CATALOG_DIR = Path("catalog")


def save_key(product):
    return product.get("key") or product.get("url") or product.get("title")


def load_saved():
    global SAVED_ITEMS
    path = OUTPUT / "saved.json"
    if not path.is_file():
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        SAVED_ITEMS = data.get("items", []) if isinstance(data, dict) else data
    except Exception:
        SAVED_ITEMS = []


def wipe_catalog(catalog_dir):
    catalog_dir = Path(catalog_dir)
    catalog_file = catalog_dir / "catalog.json"
    if not catalog_file.is_file():
        return 0
    try:
        previous = json.loads(catalog_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        previous = {}
    backup = catalog_dir / "catalog_backup.json"
    backup.write_text(json.dumps(previous, indent=2, ensure_ascii=False) + "\n",
                      encoding="utf-8")
    empty = {"generated_at": datetime.now(timezone.utc).isoformat(),
             "products": [], "sources": [], "categories": []}
    catalog_file.write_text(json.dumps(empty, indent=2, ensure_ascii=False) + "\n",
                            encoding="utf-8")
    (catalog_dir / "index.html").write_text(catalog_ui.render_dashboard(empty, live=True),
                                            encoding="utf-8")
    return len(previous.get("products") or [])


def write_saved():
    path = OUTPUT / "saved.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"items": SAVED_ITEMS}, indent=2, ensure_ascii=False) + "\n",
                    encoding="utf-8")


def build_selection(products, meta):
    selected_dir = OUTPUT / "selected"
    retailer = selected_dir / "retailer"
    retailer.mkdir(parents=True, exist_ok=True)
    (selected_dir / "selection.json").write_text(
        json.dumps({**meta, "selected": len(products), "products": products},
                   indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (retailer / "products.json").write_text(
        json.dumps(products, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    log = [{"url": "catalog selection", "depth": 0, "type": "selection", "status": "OK",
            "products": len(products), "links": 0, "message": ""}]
    settings = {"source": "selection", "url": "catalog",
                "fetched_at": datetime.now(timezone.utc).isoformat()}
    (retailer / "index.html").write_text(
        app.render_dashboard(products, log, {}, settings), encoding="utf-8")
    run_test.execute(ebay_pages=None, reuse_retailer=True, keep_selection=True,
                     output=str(selected_dir), as_of=datetime.now(timezone.utc))
    return {"selected": len(products), "output": str(selected_dir.resolve()),
            "top10": "/selected/", "comparisons": "/selected/comparisons/",
            "capture": "./watch_ebay.command ebay_saved --output catalog/selected --keep-selection"}


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, content_type="text/html; charset=utf-8"):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _file(self, path):
        target = Path(path)
        if not target.is_file():
            return self._send(404, "Not generated yet.")
        self._send(200, target.read_bytes())

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            return self._send(200, catalog_ui.render_dashboard(PAYLOAD, live=True))
        if self.path == "/api/catalog":
            return self._send(200, json.dumps(PAYLOAD, ensure_ascii=False),
                              "application/json; charset=utf-8")
        if self.path == "/api/saved":
            with LOCK:
                items = list(SAVED_ITEMS)
            return self._send(200, json.dumps({"items": items}, ensure_ascii=False),
                              "application/json; charset=utf-8")
        if self.path == "/selected/":
            return self._file(OUTPUT / "selected" / "index.html")
        if self.path == "/selected/comparisons/":
            return self._file(OUTPUT / "selected" / "comparisons" / "index.html")
        if self.path == "/selected/retailer/":
            return self._file(OUTPUT / "selected" / "retailer" / "index.html")
        if self.path == "/selected/selection.json":
            return self._file(OUTPUT / "selected" / "selection.json")
        return self._send(404, "Not found.")

    def do_POST(self):
        global PAYLOAD
        try:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length) or b"{}")
            if self.path == "/api/wipe":
                with LOCK:
                    removed = wipe_catalog(CATALOG_DIR)
                    SAVED_ITEMS.clear()
                    write_saved()
                    PAYLOAD = {"generated_at": datetime.now(timezone.utc).isoformat(),
                               "products": [], "sources": [], "categories": []}
                return self._send(200, json.dumps({"ok": True, "removed": removed},
                                                  ensure_ascii=False),
                                  "application/json; charset=utf-8")
            if self.path == "/api/save":
                product = body.get("product") or {}
                key = body.get("key") or save_key(product)
                with LOCK:
                    if body.get("saved"):
                        if not any(save_key(item) == key for item in SAVED_ITEMS):
                            SAVED_ITEMS.append(product)
                    else:
                        SAVED_ITEMS[:] = [item for item in SAVED_ITEMS
                                          if save_key(item) != key]
                    write_saved()
                    items = list(SAVED_ITEMS)
                return self._send(200, json.dumps({"items": items, "saved": len(items)},
                                                  ensure_ascii=False),
                                  "application/json; charset=utf-8")
            if self.path == "/api/use-saved":
                with LOCK:
                    items = list(SAVED_ITEMS)
                if not items:
                    return self._send(400, json.dumps({"error": "No saved items yet."}),
                                      "application/json; charset=utf-8")
                result = build_selection(items, {"source": "saved"})
                return self._send(200, json.dumps(result, ensure_ascii=False),
                                  "application/json; charset=utf-8")
            if self.path == "/api/select":
                sources = body.get("sources") or None
                categories = [body["category"]] if body.get("category") else None
                rows = catalog_ui.filter_sort(
                    PAYLOAD.get("products", []), sources=sources, categories=categories,
                    query=body.get("query", ""), both_prices=bool(body.get("both_prices")),
                    sort=body.get("sort", "discount"), top=body.get("top", 20),
                    observed_after=body.get("observed_after"),
                    observed_before=body.get("observed_before"))
                if not rows:
                    return self._send(400, json.dumps({"error": "No products match those filters."}),
                                      "application/json; charset=utf-8")
                result = build_selection(rows, {"filters": body})
                return self._send(200, json.dumps(result, ensure_ascii=False),
                                  "application/json; charset=utf-8")
            return self._send(404, "Not found.")
        except Exception as exc:
            return self._send(500, json.dumps({"error": str(exc)[:300]}),
                              "application/json; charset=utf-8")

    def log_message(self, *_args):
        pass


def main(argv=None):
    global PAYLOAD, OUTPUT
    parser = argparse.ArgumentParser(description="Serve the unified catalog, saved items and selection API")
    parser.add_argument("--catalog", default="catalog", help="Catalog folder")
    parser.add_argument("--output", default="catalog", help="Selection output folder")
    parser.add_argument("--port", type=int, default=8770)
    parser.add_argument("--no-open", action="store_true")
    args = parser.parse_args(argv)
    global CATALOG_DIR
    CATALOG_DIR = Path(args.catalog)
    catalog_file = CATALOG_DIR / "catalog.json"
    if not catalog_file.is_file():
        raise SystemExit("No catalog.json. Run ./run_catalog.command or build_catalog.py first.")
    PAYLOAD = json.loads(catalog_file.read_text(encoding="utf-8"))
    OUTPUT = Path(args.output)
    load_saved()
    port = args.port
    server = None
    for candidate in range(args.port, args.port + 15):
        try:
            server = ThreadingHTTPServer(("127.0.0.1", candidate), Handler)
            port = candidate
            break
        except OSError:
            continue
    if server is None:
        raise SystemExit("Could not find a free local port.")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{port}/"
    print("Unified catalog:", url, flush=True)
    print("Saved items:", len(SAVED_ITEMS), "|", (OUTPUT / "saved.json").resolve())
    print("Selection output:", (OUTPUT / "selected").resolve())
    print("Press Ctrl+C to stop.")
    if not args.no_open:
        webbrowser.open(url)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.shutdown()


if __name__ == "__main__":
    main()
