"""Angel One SmartAPI WebSocket (or mock generator) -> one JSON schema -> Kafka topic."""
import json
import logging
import os
import random
import signal
import sys
import threading
import time
import uuid
from datetime import UTC, datetime

from confluent_kafka import Producer
from confluent_kafka.admin import AdminClient, NewTopic
from market_hours import is_market_open, now_ist
from watchlist import EXCHANGE_TYPES, TOKEN_TO_SYMBOL, WATCHLIST, subscription_list

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"),
                    format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("producer")

BOOTSTRAP = os.getenv("KAFKA_BOOTSTRAP_SERVERS", "localhost:29092")
TOPIC = os.getenv("KAFKA_TOPIC", "market_ticks")
MODE = os.getenv("PRODUCER_MODE", "mock").lower()
MOCK_IGNORE_HOURS = os.getenv("MOCK_IGNORE_MARKET_HOURS", "true").lower() == "true"

stop_event = threading.Event()
stats = {"sent": 0, "failed": 0}


# ---------------------------------------------------------------- Kafka
def build_producer() -> Producer:
    return Producer({
        "bootstrap.servers": BOOTSTRAP,
        "acks": "all",                 # wait for all in-sync replicas
        "enable.idempotence": True,    # retries never create duplicates
        "linger.ms": 50,               # batch for up to 50 ms
        "compression.type": "zstd",
        "client.id": f"market-producer-{MODE}",
    })


def ensure_topic(partitions: int = 3) -> None:
    """Create the topic if missing (idempotent)."""
    admin = AdminClient({"bootstrap.servers": BOOTSTRAP})
    for attempt in range(30):
        try:
            if TOPIC in admin.list_topics(timeout=5).topics:
                return
            admin.create_topics([NewTopic(TOPIC, num_partitions=partitions, replication_factor=1,
                                          config={"retention.ms": str(7 * 24 * 3600 * 1000)})])[TOPIC].result()
            log.info("created topic %s", TOPIC)
            return
        except Exception as exc:  # broker may still be starting
            log.warning("waiting for Kafka (%s/30): %s", attempt + 1, exc)
            time.sleep(2)
    sys.exit("Kafka not reachable")


def on_delivery(err, msg):
    if err is not None:
        stats["failed"] += 1
        log.error("delivery failed for key=%s: %s", msg.key(), err)
    else:
        stats["sent"] += 1


def publish(producer: Producer, event: dict) -> None:
    # key = token -> all ticks of one instrument go to one partition, in order
    producer.produce(TOPIC, key=event["token"].encode(),
                     value=json.dumps(event, separators=(",", ":")).encode(),
                     on_delivery=on_delivery)
    producer.poll(0)


def make_event(**fields) -> dict:
    """One canonical schema for every source."""
    return {"event_id": str(uuid.uuid4()),
            "produced_at": datetime.now(UTC).isoformat(timespec="milliseconds"),
            "schema_version": 1, **fields}


# ---------------------------------------------------------------- Angel One
def run_angelone(producer: Producer) -> None:
    import pyotp
    from SmartApi import SmartConnect
    from SmartApi.smartWebSocketV2 import SmartWebSocketV2

    api_key = os.environ["ANGEL_API_KEY"]
    client_code = os.environ["ANGEL_CLIENT_CODE"]
    pin = os.environ["ANGEL_PIN"]
    totp_secret = os.environ["ANGEL_TOTP_SECRET"]

    def login():
        api = SmartConnect(api_key)
        session = api.generateSession(client_code, pin, pyotp.TOTP(totp_secret).now())
        if not session or not session.get("status"):
            raise RuntimeError(f"Angel One login failed: {session}")
        return session["data"]["jwtToken"], api.getfeedToken()

    def to_rupees(v):
        # WebSocket V2 sends NSE/BSE cash prices in paise
        return None if v is None else round(v / 100.0, 2)

    def on_data(_ws, msg):
        try:
            if not isinstance(msg, dict) or "token" not in msg:
                return
            token = str(msg["token"]).strip("\x00")
            publish(producer, make_event(
                source="angelone",
                exchange=EXCHANGE_TYPES.get(msg.get("exchange_type"), "UNKNOWN"),
                token=token, symbol=TOKEN_TO_SYMBOL.get(token, token),
                ltp=to_rupees(msg.get("last_traded_price")),
                ltq=msg.get("last_traded_quantity"),
                avg_price=to_rupees(msg.get("average_traded_price")),
                volume=msg.get("volume_trade_for_the_day"),
                total_buy_qty=msg.get("total_buy_quantity"),
                total_sell_qty=msg.get("total_sell_quantity"),
                open=to_rupees(msg.get("open_price_of_the_day")),
                high=to_rupees(msg.get("high_price_of_the_day")),
                low=to_rupees(msg.get("low_price_of_the_day")),
                prev_close=to_rupees(msg.get("closed_price")),
                exchange_ts=msg.get("exchange_timestamp"),   # epoch ms
                seq=msg.get("sequence_number"),
            ))
        except Exception:
            log.exception("bad tick: %s", msg)

    backoff = 5
    while not stop_event.is_set():
        if not is_market_open():
            log.info("market closed (%s IST) - sleeping 60s", now_ist().strftime("%a %H:%M"))
            stop_event.wait(60)
            continue
        try:
            jwt, feed_token = login()
            sws = SmartWebSocketV2(jwt, api_key, client_code, feed_token)
            sws.on_open = lambda ws, s=sws: s.subscribe("market_feed", 2, subscription_list())  # 2 = QUOTE
            sws.on_data = on_data
            sws.on_error = lambda ws, err: log.error("websocket error: %s", err)
            sws.on_close = lambda ws: log.warning("websocket closed")
            log.info("connecting to Angel One WebSocket for %d instruments", len(WATCHLIST))
            sws.connect()  # blocks until the socket closes
            backoff = 5
        except Exception:
            log.exception("Angel One stream failed, retrying in %ss", backoff)
        stop_event.wait(backoff)
        backoff = min(backoff * 2, 300)


# ---------------------------------------------------------------- Mock
def run_mock(producer: Producer) -> None:
    """Random-walk prices so you can test without an API."""
    state = {t: {"symbol": s, "ex": EXCHANGE_TYPES[e], "prev_close": p, "open": p, "high": p,
                 "low": p, "ltp": p, "volume": 0, "pv": 0.0, "seq": 0}
             for t, s, e, p in WATCHLIST}
    while not stop_event.is_set():
        if not MOCK_IGNORE_HOURS and not is_market_open():
            stop_event.wait(60)
            continue
        for token, s in state.items():
            s["ltp"] = round(max(1.0, s["ltp"] * (1 + random.gauss(0, 0.0008))), 2)
            qty = random.randint(1, 500)
            s["volume"] += qty
            s["pv"] += s["ltp"] * qty
            s["high"], s["low"] = max(s["high"], s["ltp"]), min(s["low"], s["ltp"])
            s["seq"] += 1
            publish(producer, make_event(
                source="mock", exchange=s["ex"], token=token, symbol=s["symbol"],
                ltp=s["ltp"], ltq=qty, avg_price=round(s["pv"] / s["volume"], 2),
                volume=s["volume"], total_buy_qty=random.randint(1000, 90000),
                total_sell_qty=random.randint(1000, 90000), open=s["open"], high=s["high"],
                low=s["low"], prev_close=s["prev_close"],
                exchange_ts=int(time.time() * 1000), seq=s["seq"]))
        stop_event.wait(1.0)


# ---------------------------------------------------------------- main
def report_stats():
    while not stop_event.wait(30):
        log.info("stats sent=%d failed=%d", stats["sent"], stats["failed"])


def main():
    def shutdown(*_):
        log.info("shutdown requested")
        stop_event.set()

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)

    ensure_topic()
    producer = build_producer()
    threading.Thread(target=report_stats, daemon=True).start()
    log.info("producer starting in %s mode -> %s / %s", MODE, BOOTSTRAP, TOPIC)

    runner = run_angelone if MODE == "angelone" else run_mock
    worker = threading.Thread(target=runner, args=(producer,), daemon=True)
    worker.start()
    while worker.is_alive() and not stop_event.is_set():
        worker.join(1)

    remaining = producer.flush(15)  # don't lose buffered messages on shutdown
    log.info("flushed, %d messages left undelivered", remaining)


if __name__ == "__main__":
    main()