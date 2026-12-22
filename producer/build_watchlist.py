"""
Build producer/watchlist.csv (and dbt/seeds/instruments.csv).

Default: NIFTY 50 stocks + the NIFTY 50 index (51 instruments).
Add --next50 to include NIFTY NEXT 50 stocks and the NIFTY BANK / NEXT 50 indices too.

Run it on your machine (not in Docker), then rebuild the producer:
    python producer/build_watchlist.py            # NIFTY 50 only
    python producer/build_watchlist.py --next50   # NIFTY 50 + NIFTY NEXT 50
    docker compose up -d --build producer

Re-run after NSE's semi-annual index rebalancing (around March and September).

Inputs:
  * NSE index constituent CSVs (downloaded automatically; if NSE blocks the download,
    save them from nseindia.com into producer/ with the names below and run again)
  * Angel One scrip master JSON (maps "RELIANCE-EQ" -> token "2885")
"""
import csv
import io
import json
import os
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

INDEX_FILES = {
    "NIFTY 50": ("ind_nifty50list.csv", [
        "https://archives.nseindia.com/content/indices/ind_nifty50list.csv",
        "https://www.niftyindices.com/IndexConstituent/ind_nifty50list.csv",
    ]),
    "NIFTY NEXT 50": ("ind_niftynext50list.csv", [
        "https://archives.nseindia.com/content/indices/ind_niftynext50list.csv",
        "https://www.niftyindices.com/IndexConstituent/ind_niftynext50list.csv",
    ]),
}
SCRIP_MASTER = "https://margincalculator.angelbroking.com/OpenAPI_File/files/OpenAPIScripMaster.json"

# Index tokens to stream too (Angel One index tokens on NSE, exchangeType 1)
INDEX_ROWS = [("99926000", "NIFTY 50", "Nifty 50 Index")]
EXTRA_INDEX_ROWS = [("99926009", "NIFTY BANK", "Nifty Bank Index")]
WITH_NEXT50 = "--next50" in sys.argv

HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64)", "Accept": "text/csv,*/*"}


def fetch(url: str, timeout: int = 60) -> bytes:
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def load_constituents(index_name: str) -> list[dict]:
    filename, urls = INDEX_FILES[index_name]
    local = os.path.join(HERE, filename)
    for url in urls:
        try:
            data = fetch(url)
            if b"Symbol" in data[:500]:
                with open(local, "wb") as f:   # keep a copy for next time
                    f.write(data)
                print(f"downloaded {index_name} list from {url}")
                break
        except Exception as exc:
            print(f"  could not download {url}: {exc}")
    if not os.path.exists(local):
        sys.exit(f"No list for {index_name}. Download it from nseindia.com "
                 f"and save it as producer/{filename}")
    with open(local, encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    print(f"{index_name}: {len(rows)} stocks")
    return rows


def main():
    constituents = []
    indexes = list(INDEX_FILES) if WITH_NEXT50 else ["NIFTY 50"]
    for index_name in indexes:
        for r in load_constituents(index_name):
            constituents.append({**r, "index": index_name})

    print("downloading Angel One scrip master (large file, ~1 min)...")
    scrips = json.load(io.BytesIO(fetch(SCRIP_MASTER, timeout=180)))
    nse_tokens = {s["symbol"]: s["token"] for s in scrips if s.get("exch_seg") == "NSE"}

    # Find the NIFTY NEXT 50 index token too, if the scrip master lists it
    index_rows = list(INDEX_ROWS) + (EXTRA_INDEX_ROWS if WITH_NEXT50 else [])
    for s in scrips if WITH_NEXT50 else []:
        if s.get("exch_seg") == "NSE" and s.get("instrumenttype") == "AMXIDX" and \
                s.get("symbol", "").upper() in ("NIFTY NEXT 50", "NIFTYNXT50"):
            index_rows.append((s["token"], "NIFTY NEXT 50", "Nifty Next 50 Index"))
            break

    watch, seed, missing = [], [], []
    for token, symbol, name in index_rows:
        watch.append((token, symbol, 1, "INDEX"))
        seed.append((token, symbol, name, "INDEX", "Index"))
    for c in constituents:
        symbol = f"{c['Symbol'].strip()}-{(c.get('Series') or 'EQ').strip()}"
        token = nse_tokens.get(symbol)
        if not token:
            missing.append(symbol)
            continue
        watch.append((token, symbol, 1, c["index"]))
        seed.append((token, symbol, c["Company Name"].strip(), "EQUITY", c.get("Industry", "").strip()))

    with open(os.path.join(HERE, "watchlist.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["token", "symbol", "exchange_type", "group"])
        w.writerows(watch)

    seed_dir = os.path.join(ROOT, "dbt", "seeds")
    os.makedirs(seed_dir, exist_ok=True)
    with open(os.path.join(seed_dir, "instruments.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["token", "symbol", "company_name", "instrument_type", "sector"])
        w.writerows(seed)

    print(f"\nwrote producer/watchlist.csv with {len(watch)} instruments "
          f"({len(index_rows)} indices + {len(watch) - len(index_rows)} stocks)")
    print("wrote dbt/seeds/instruments.csv")
    if missing:
        print(f"WARNING: no Angel One token found for {len(missing)} symbols: {', '.join(missing)}")


if __name__ == "__main__":
    main()