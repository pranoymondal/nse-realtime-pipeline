"""Register (or update) the Snowflake sink connector via the Kafka Connect REST API."""
import json
import os
import sys
import time
import urllib.error
import urllib.request

CONNECT_URL = os.getenv("CONNECT_URL", "http://connect:8083")
NAME = "snowflake_market_ticks_sink"
KEY_FILE = os.getenv("SNOWFLAKE_KAFKA_KEY_FILE", "/keys/svc_kafka_rsa_key.p8")


def private_key_body(path: str) -> str:
    """The connector wants the key as one line, without the BEGIN/END lines."""
    with open(path) as f:
        return "".join(line.strip() for line in f if "-----" not in line)


def env(name: str) -> str:
    val = os.getenv(name)
    if not val:
        sys.exit(f"missing environment variable {name}")
    return val


def config() -> dict:
    topic = os.getenv("KAFKA_TOPIC", "market_ticks")
    return {
        "connector.class": "com.snowflake.kafka.connector.SnowflakeStreamingSinkConnector",
        "tasks.max": "1",
        "topics": topic,
        "snowflake.topic2table.map": f"{topic}:MARKET_TICKS",
        "snowflake.url.name": f"https://{env('SNOWFLAKE_ACCOUNT')}.snowflakecomputing.com",
        "snowflake.user.name": env("SNOWFLAKE_KAFKA_USER"),
        "snowflake.role.name": env("SNOWFLAKE_KAFKA_ROLE"),
        "snowflake.private.key": private_key_body(KEY_FILE),
        "snowflake.database.name": env("SNOWFLAKE_DATABASE"),
        "snowflake.schema.name": "RAW",
        "snowflake.enable.schematization": "false",   # land raw JSON in RECORD_CONTENT
        "key.converter": "org.apache.kafka.connect.storage.StringConverter",
        "value.converter": "org.apache.kafka.connect.json.JsonConverter",
        "value.converter.schemas.enable": "false",
        "snowflake.streaming.validate.compatibility.with.classic": "false",
        "errors.tolerance": "all",                    # bad records -> dead-letter topic
        "errors.log.enable": "true",
        "errors.deadletterqueue.topic.name": f"{topic}_dlq",
        "errors.deadletterqueue.topic.replication.factor": "1",
        "errors.deadletterqueue.context.headers.enable": "true",
    }


def request(method: str, path: str, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"{CONNECT_URL}{path}", data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read() or b"{}")


def main():
    for attempt in range(60):  # Connect takes a while to boot
        try:
            plugins = request("GET", "/connector-plugins")
            if not any("Snowflake" in p["class"] for p in plugins):
                sys.exit("Snowflake connector plugin not found - check the connect image build")
            break
        except (urllib.error.URLError, ConnectionError) as exc:
            print(f"waiting for Kafka Connect ({attempt + 1}/60): {exc}")
            time.sleep(5)
    else:
        sys.exit("Kafka Connect not reachable")

    try:
        result = request("PUT", f"/connectors/{NAME}/config", config())
        print(f"connector '{result.get('name')}' registered")
    except urllib.error.HTTPError as exc:
        sys.exit(f"registration failed: {exc.code} {exc.read().decode()}")

    time.sleep(10)
    print(json.dumps(request("GET", f"/connectors/{NAME}/status"), indent=2))


if __name__ == "__main__":
    main()