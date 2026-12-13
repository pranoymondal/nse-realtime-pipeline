"""
Classic Snowpipe path:  Kafka -> NDJSON.gz files -> PUT to internal stage -> Snowpipe REST insertFiles
                        -> pipe runs COPY INTO RAW.MARKET_TICKS_SNOWPIPE
Own consumer group, so it gets every tick independently of Kafka Connect.
Kafka offsets are committed only after Snowpipe accepted the file (at-least-once delivery).
"""
import base64
import gzip
import hashlib
import json
import logging
import os
import signal
import sys
import tempfile
import time
import urllib.request
import uuid
from datetime import UTC, datetime

import jwt  # PyJWT
import snowflake.connector
from confluent_kafka import Consumer, KafkaException
from cryptography.hazmat.primitives import serialization

logging.basicConfig(level="INFO", format="%(asctime)s %(levelname)s snowpipe-loader %(message)s")
log = logging.getLogger()

BOOTSTRAP = os.getenv("KAFKA_BOOTSTRAP_SERVERS", "kafka:9092")
TOPIC = os.getenv("KAFKA_TOPIC", "market_ticks")
ACCOUNT = os.environ["SNOWFLAKE_ACCOUNT"]              # e.g. ABCDEFG-XY12345
USER = os.getenv("SNOWFLAKE_KAFKA_USER", "SVC_KAFKA")
ROLE = os.getenv("SNOWFLAKE_KAFKA_ROLE", "KAFKA_INGEST_ROLE")
DATABASE = os.getenv("SNOWFLAKE_DATABASE", "MARKET_DB")
SCHEMA = "RAW"
STAGE = "TICKS_STAGE"
PIPE = f"{DATABASE}.{SCHEMA}.TICKS_PIPE"
KEY_FILE = os.getenv("SNOWFLAKE_KAFKA_KEY_FILE", "/keys/svc_kafka_rsa_key.p8")
FLUSH_SECONDS = int(os.getenv("SNOWPIPE_FLUSH_SECONDS", "60"))   # write a file at least every minute
FLUSH_ROWS = int(os.getenv("SNOWPIPE_FLUSH_ROWS", "10000"))      # ...or when this many ticks are buffered

running = True


# ------------------------------------------------------------------ auth
def load_key():
    with open(KEY_FILE, "rb") as f:
        return serialization.load_pem_private_key(f.read(), password=None)


def make_jwt(private_key) -> str:
    """Key-pair JWT the Snowpipe REST API accepts (valid 59 minutes)."""
    account = ACCOUNT.upper().replace(".", "-")
    user = USER.upper()
    public_der = private_key.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    fingerprint = "SHA256:" + base64.b64encode(hashlib.sha256(public_der).digest()).decode()
    now = int(time.time())
    payload = {"iss": f"{account}.{user}.{fingerprint}", "sub": f"{account}.{user}",
               "iat": now, "exp": now + 59 * 60}
    return jwt.encode(payload, private_key, algorithm="RS256")


def snowflake_session(private_key):
    der = private_key.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption())
    return snowflake.connector.connect(account=ACCOUNT, user=USER, role=ROLE, private_key=der,
                                       database=DATABASE, schema=SCHEMA,
                                       session_parameters={"QUERY_TAG": "snowpipe_loader"})


# ------------------------------------------------------------------ Snowpipe steps
def write_file(rows: list[bytes]) -> tuple[str, str]:
    """Write buffered ticks as newline-delimited JSON, gzip-compressed."""
    name = f"ticks_{datetime.now(UTC):%Y%m%dT%H%M%S}_{uuid.uuid4().hex[:8]}.json.gz"
    path = os.path.join(tempfile.gettempdir(), name)
    with gzip.open(path, "wb") as f:
        f.write(b"\n".join(rows) + b"\n")
    return name, path


def put_file(conn, local_path: str) -> None:
    """PUT uploads the file into the internal stage (no warehouse needed)."""
    conn.cursor().execute(
        f"PUT 'file://{local_path}' @{STAGE}/ticks/ AUTO_COMPRESS=FALSE OVERWRITE=FALSE")


def insert_files(token: str, staged_name: str) -> dict:
    """Tell Snowpipe which staged file to load. Snowpipe then runs the pipe's COPY INTO."""
    url = (f"https://{ACCOUNT}.snowflakecomputing.com/v1/data/pipes/{PIPE}/insertFiles"
           f"?requestId={uuid.uuid4()}")
    body = json.dumps({"files": [{"path": f"ticks/{staged_name}"}]}).encode()
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Authorization": f"Bearer {token}", "Content-Type": "application/json",
        "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())


# ------------------------------------------------------------------ main loop
def main():
    def stop(*_):
        global running
        running = False

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    key = load_key()
    conn = snowflake_session(key)
    token, token_born = make_jwt(key), time.time()

    consumer = Consumer({
        "bootstrap.servers": BOOTSTRAP,
        "group.id": "snowpipe-loader",          # separate group -> independent copy of the stream
        "auto.offset.reset": "earliest",        # first run: start from the oldest tick Kafka still has
        "enable.auto.commit": False,            # commit only after Snowpipe accepted the file
    })
    consumer.subscribe([TOPIC])
    log.info("consuming %s -> stage @%s -> pipe %s (flush every %ss or %s rows)",
             TOPIC, STAGE, PIPE, FLUSH_SECONDS, FLUSH_ROWS)

    buffer: list[bytes] = []
    last_flush = time.time()
    while running:
        msg = consumer.poll(1.0)
        if msg is not None:
            if msg.error():
                raise KafkaException(msg.error())
            buffer.append(msg.value())

        due = buffer and (len(buffer) >= FLUSH_ROWS or time.time() - last_flush >= FLUSH_SECONDS)
        if not due:
            continue
        if time.time() - token_born > 50 * 60:   # refresh the JWT before it expires
            token, token_born = make_jwt(key), time.time()

        name, path = write_file(buffer)
        try:
            put_file(conn, path)
            result = insert_files(token, name)
            consumer.commit(asynchronous=False)
            log.info("file %s: %d ticks staged, Snowpipe says %s",
                     name, len(buffer), result.get("responseCode"))
            buffer.clear()
        except snowflake.connector.errors.Error:
            log.exception("PUT failed - reconnecting and retrying next cycle")
            conn = snowflake_session(key)
        except Exception:
            log.exception("insertFiles failed - will retry next cycle")
        finally:
            os.remove(path)
            last_flush = time.time()

    consumer.close()
    conn.close()
    log.info("stopped")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        log.exception("fatal")
        sys.exit(1)