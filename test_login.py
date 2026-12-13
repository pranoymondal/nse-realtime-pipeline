import os
import pyotp
from SmartApi import SmartConnect

api = SmartConnect(os.environ["ANGEL_API_KEY"])
session = api.generateSession(
    os.environ["ANGEL_CLIENT_CODE"],
    os.environ["ANGEL_PIN"],
    pyotp.TOTP(os.environ["ANGEL_TOTP_SECRET"]).now(),
)
print("login ok:", session.get("status"), session.get("message"))
print("SBIN LTP:", api.ltpData("NSE", "SBIN-EQ", "3045"))