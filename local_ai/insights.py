"""
Free AI insights: a local LLM (Ollama) writes short descriptive notes per instrument
and stores them in ANALYTICS.MART_AI_INSIGHTS - the same table the dashboard reads.
Runs once per hour (market hours, or always in mock mode); only the biggest movers get a note.
"""
import json
import logging
import os
import time
import urllib.request
from datetime import datetime
from datetime import time as dtime
from zoneinfo import ZoneInfo

import snowflake.connector
from cryptography.hazmat.primitives import serialization

logging.basicConfig(level="INFO", format="%(asctime)s %(levelname)s local-ai %(message)s")
log = logging.getLogger()

IST = ZoneInfo("Asia/Kolkata")
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://ollama:11434")
MODEL = os.getenv("LOCAL_AI_MODEL", "qwen2.5:1.5b")
LIMIT = int(os.getenv("LOCAL_AI_LIMIT", "15"))          # notes per hour (biggest movers + indices)
ALWAYS_ON = os.getenv("PRODUCER_MODE", "mock").lower() == "mock"
KEY_FILE = os.getenv("SNOWFLAKE_DBT_KEY_FILE", "/keys/svc_dbt_rsa_key.p8")

DDL = """
CREATE TABLE IF NOT EXISTS MART_AI_INSIGHTS (
    token          VARCHAR,
    symbol         VARCHAR,
    trade_date     DATE,
    insight_hour   TIMESTAMP_NTZ,
    last_price     NUMBER(18, 2),
    change_pct     NUMBER(10, 2),
    model_used     VARCHAR,
    insight_text   VARCHAR,
    generated_at   TIMESTAMP_NTZ
)"""

# Indices always; then the instruments that moved most today. Skip ones already done this hour.
PICK = """
SELECT s.token, s.symbol, s.company_name, s.trade_date, s.last_price, s.prev_close, s.change_pct,
       s.day_low, s.day_high, s.range_position, s.vwap, s.pct_vs_vwap,
       s.intraday_volatility_pct, s.buy_sell_qty_ratio,
       o.move_label, o.vwap_label, o.range_label, o.order_book_label
FROM MART_INTRADAY_SUMMARY s
JOIN MART_OBSERVATIONS o ON o.token = s.token
WHERE NOT EXISTS (SELECT 1 FROM MART_AI_INSIGHTS a
                  WHERE a.token = s.token AND a.insight_hour = %(hour)s)
ORDER BY IFF(s.instrument_type = 'INDEX', 0, 1), ABS(s.change_pct) DESC NULLS LAST
LIMIT %(limit)s"""

INSERT = """
INSERT INTO MART_AI_INSIGHTS
  (token, symbol, trade_date, insight_hour, last_price, change_pct, model_used, insight_text, generated_at)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)"""


def connect():
    with open(KEY_FILE, "rb") as f:
        key = serialization.load_pem_private_key(f.read(), password=None)
    der = key.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption())
    return snowflake.connector.connect(
        account=os.environ["SNOWFLAKE_ACCOUNT"],
        user=os.getenv("SNOWFLAKE_DBT_USER", "SVC_DBT"),
        role=os.getenv("SNOWFLAKE_DBT_ROLE", "TRANSFORM_ROLE"),
        warehouse=os.getenv("SNOWFLAKE_WAREHOUSE", "MARKET_WH"),
        database=os.getenv("SNOWFLAKE_DATABASE", "MARKET_DB"),
        schema="ANALYTICS", private_key=der,
        session_parameters={"QUERY_TAG": "local_ai_insights"})


def ollama(path: str, body: dict, timeout: int = 600) -> dict:
    req = urllib.request.Request(f"{OLLAMA_URL}{path}", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read())


def ensure_model():
    """Download the model into Ollama once (it is cached in the ollama-data volume)."""
    for attempt in range(30):
        try:
            log.info("pulling model %s (first time can take a few minutes)", MODEL)
            ollama("/api/pull", {"model": MODEL, "stream": False}, timeout=1800)
            return
        except Exception as exc:
            log.warning("Ollama not ready (%s/30): %s", attempt + 1, exc)
            time.sleep(10)
    raise SystemExit("Ollama not reachable")


def prompt(r: dict) -> str:
    return (
        "You are a neutral market data analyst writing for a personal dashboard. "
        "Using ONLY the numbers below, write 2-3 short sentences describing what happened in this "
        "instrument today. Do NOT give buy, sell or hold advice, price targets, or predictions. "
        "Do not invent any facts or news.\n"
        f"Instrument: {r['COMPANY_NAME'] or r['SYMBOL']} ({r['SYMBOL']})\n"
        f"Last price: {r['LAST_PRICE']}, previous close: {r['PREV_CLOSE']}\n"
        f"Change: {r['CHANGE_PCT']}%\n"
        f"Day range: {r['DAY_LOW']} - {r['DAY_HIGH']} (position in range: {r['RANGE_POSITION']})\n"
        f"VWAP: {r['VWAP']} ({r['PCT_VS_VWAP']}% vs VWAP)\n"
        f"Intraday volatility (daily %): {r['INTRADAY_VOLATILITY_PCT']}\n"
        f"Pending buy/sell quantity ratio: {r['BUY_SELL_QTY_RATIO']}\n"
        f"Rule-based labels: {r['MOVE_LABEL']}; {r['VWAP_LABEL']}; {r['RANGE_LABEL']}; "
        f"{r['ORDER_BOOK_LABEL']}"
    )


def run_once(conn) -> int:
    hour = datetime.now(IST).replace(minute=0, second=0, microsecond=0, tzinfo=None)
    cur = conn.cursor(snowflake.connector.DictCursor)
    cur.execute(PICK, {"hour": hour, "limit": LIMIT})
    rows = cur.fetchall()
    done = 0
    for r in rows:
        started = time.time()
        out = ollama("/api/generate", {"model": MODEL, "prompt": prompt(r), "stream": False,
                                       "options": {"temperature": 0.2, "num_predict": 160}})
        text = out.get("response", "").strip()
        if not text:
            continue
        conn.cursor().execute(INSERT, (r["TOKEN"], r["SYMBOL"], r["TRADE_DATE"], hour,
                                       r["LAST_PRICE"], r["CHANGE_PCT"], f"ollama:{MODEL}",
                                       text, datetime.now(IST).replace(tzinfo=None)))
        done += 1
        log.info("%s: note written in %.1fs", r["SYMBOL"], time.time() - started)
    return done


def in_window() -> bool:
    now = datetime.now(IST)
    return ALWAYS_ON or (now.weekday() < 5 and dtime(9, 30) <= now.time() <= dtime(16, 0))


def main():
    ensure_model()
    conn = connect()
    conn.cursor().execute(DDL)
    log.info("ready: model=%s, up to %d notes per hour", MODEL, LIMIT)
    while True:
        if in_window():
            try:
                log.info("hourly run: %d notes written", run_once(conn))
            except snowflake.connector.errors.DatabaseError:
                log.exception("Snowflake error - reconnecting")
                conn = connect()
            except Exception:
                log.exception("run failed - will retry in 10 minutes")
                time.sleep(600)
                continue
        time.sleep(300)   # check every 5 minutes; each instrument gets at most one note per hour


if __name__ == "__main__":
    main()