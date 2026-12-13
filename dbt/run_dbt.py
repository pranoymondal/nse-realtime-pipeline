"""
Tiny scheduler for dbt (runs inside the dbt container).
  * at start-up:     dbt seed + full build (so tables exist)
  * every N seconds: build the 'frequent' models (market hours, or always in mock mode)
  * once per hour:   the AI insights model, if ENABLE_AI=true
"""
import logging
import os
import subprocess
import sys
import time
from datetime import datetime
from datetime import time as dtime
from zoneinfo import ZoneInfo

logging.basicConfig(level="INFO", format="%(asctime)s %(levelname)s dbt-runner %(message)s")
log = logging.getLogger()

IST = ZoneInfo("Asia/Kolkata")
INTERVAL = int(os.getenv("DBT_INTERVAL_SECONDS", "900"))
ENABLE_AI = os.getenv("ENABLE_AI", "false").lower() == "true"
AI_MODEL = os.getenv("AI_MODEL", "llama3.1-8b")
ALWAYS_ON = os.getenv("PRODUCER_MODE", "mock").lower() == "mock"


def dbt(*args: str) -> bool:
    cmd = ["dbt", *args, "--profiles-dir", ".", "--vars",
           f"{{enable_ai: {str(ENABLE_AI).lower()}, ai_model: '{AI_MODEL}'}}"]
    log.info("running: %s", " ".join(cmd))
    ok = subprocess.run(cmd).returncode == 0
    if not ok:
        log.error("FAILED: %s", " ".join(args))
    return ok


def in_window() -> bool:
    now = datetime.now(IST)
    return ALWAYS_ON or (now.weekday() < 5 and dtime(9, 15) <= now.time() <= dtime(15, 50))


def main():
    if not dbt("debug"):
        sys.exit("dbt cannot connect to Snowflake - check .env and keys/")
    dbt("seed")
    dbt("build", "--exclude", "tag:ai")

    last_ai_hour = None
    while True:
        if in_window():
            dbt("source", "freshness")  # warns if ticks stopped arriving
            dbt("build", "--select", "tag:frequent", "--exclude", "tag:ai")
            hour = datetime.now(IST).strftime("%Y-%m-%d %H")
            if ENABLE_AI and hour != last_ai_hour:
                if dbt("build", "--select", "tag:ai"):
                    last_ai_hour = hour
        else:
            log.info("outside market window - idle")
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()