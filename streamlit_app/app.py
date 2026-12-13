"""
NSE market dashboard (Streamlit) - reads ONLY the dbt marts in Snowflake, read-only role.

Credentials come from (in order):
  1. st.secrets["snowflake"]      -> Streamlit Community Cloud / .streamlit/secrets.toml
  2. environment variables + key file  -> docker compose
"""
import os
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import plotly.graph_objects as go
import snowflake.connector
import streamlit as st
from cryptography.hazmat.primitives import serialization

IST = ZoneInfo("Asia/Kolkata")
st.set_page_config(page_title="NSE Live Analytics", page_icon="📈", layout="wide")


# ----------------------------------------------------------------------------- data access
def _settings() -> dict:
    try:
        if "snowflake" in st.secrets:
            return dict(st.secrets["snowflake"])
    except Exception:
        pass  # no secrets file -> fall back to env vars
    with open(os.getenv("SNOWFLAKE_APP_KEY_FILE", "/keys/svc_app_rsa_key.p8")) as f:
        pem = f.read()
    return {
        "account": os.environ["SNOWFLAKE_ACCOUNT"],
        "user": os.getenv("SNOWFLAKE_APP_USER", "SVC_APP"),
        "role": os.getenv("SNOWFLAKE_APP_ROLE", "REPORTER_ROLE"),
        "warehouse": os.getenv("SNOWFLAKE_WAREHOUSE", "MARKET_WH"),
        "database": os.getenv("SNOWFLAKE_DATABASE", "MARKET_DB"),
        "schema": "ANALYTICS",
        "private_key_pem": pem,
    }


@st.cache_resource(show_spinner=False)
def get_conn():
    cfg = _settings()
    key = serialization.load_pem_private_key(cfg.pop("private_key_pem").encode(), password=None)
    der = key.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption())
    return snowflake.connector.connect(private_key=der, client_session_keep_alive=False,
                                       session_parameters={"QUERY_TAG": "streamlit_dashboard"}, **cfg)


@st.cache_data(ttl=60, show_spinner=False)  # at most one Snowflake query per minute per query text
def query(sql: str, params: tuple = ()) -> pd.DataFrame:
    def run():
        cur = get_conn().cursor()
        cur.execute(sql, params)
        return cur.fetch_pandas_all()

    try:
        df = run()
    except snowflake.connector.errors.DatabaseError:
        get_conn.clear()  # session expired / connection dropped -> reconnect once and retry
        df = run()
    df.columns = [c.lower() for c in df.columns]
    return df


def table_exists(name: str) -> bool:
    df = query("select count(*) as n from information_schema.tables "
               "where table_schema = 'ANALYTICS' and table_name = %s", (name.upper(),))
    return int(df["n"].iloc[0]) > 0


# ----------------------------------------------------------------------------- UI
st.title("📈 NSE Live Market Analytics")
st.caption("Personal analytics dashboard · Angel One SmartAPI → Kafka → Snowflake → dbt. "
           "Descriptive information only - not investment advice.")

try:
    summary = query("""
        select *,
               convert_timezone('Asia/Kolkata', refreshed_at)::timestamp_ntz as refreshed_at_ist
        from mart_intraday_summary
        order by instrument_type desc, symbol""")
except Exception as exc:
    st.error(f"Could not read from Snowflake: {exc}")
    st.info("Check that dbt has run at least once and the SVC_APP user/key are configured.")
    st.stop()

if summary.empty:
    st.warning("No data yet. Start the producer and wait for the first dbt run.")
    st.stop()

# Freshness banner: tell users exactly how current the data is (all times in IST).
now_ist = datetime.now(IST).replace(tzinfo=None)
last_tick = pd.to_datetime(summary["last_tick_ts"]).max()        # newest market tick
refreshed = pd.to_datetime(summary["refreshed_at_ist"]).max()    # when dbt last rebuilt the marts
if pd.isna(last_tick):
    last_tick = pd.Timestamp(now_ist)
age_min = (now_ist - last_tick).total_seconds() / 60
refreshed_txt = "n/a" if pd.isna(refreshed) else f"{refreshed:%d %b %Y, %H:%M:%S} IST"
col_a, col_b = st.columns([3, 1])
col_a.markdown(
    f"**Last market tick:** {last_tick:%d %b %Y, %H:%M:%S} IST  \n"
    f"**Last updated (data refresh):** {refreshed_txt}  \n"
    f"**Page loaded:** {now_ist:%d %b %Y, %H:%M:%S} IST"
)
if age_min > 20:
    col_b.warning(f"Data is {age_min:,.0f} min old")
else:
    col_b.success("Live")
if col_b.button("↻ Refresh"):
    query.clear()
    st.rerun()

# KPI cards
cols = st.columns(4)
for i, row in summary.iterrows():
    with cols[i % 4]:
        st.metric(label=row["symbol"],
                  value=f"₹{row['last_price']:,.2f}",
                  delta=None if pd.isna(row["change_pct"]) else f"{row['change_pct']:+.2f}%")

st.divider()
left, right = st.columns([2, 1])

with left:
    symbol = st.selectbox("Instrument", summary["symbol"].tolist())
    token = summary.loc[summary["symbol"] == symbol, "token"].iloc[0]
    candles = query("""
        select candle_minute, open_price, high_price, low_price, close_price, minute_volume, vwap_at_close
        from int_candles_1m
        where token = %s and trade_date = (select max(trade_date) from int_candles_1m where token = %s)
        order by candle_minute""", (token, token))
    if candles.empty:
        st.info("No candles yet for this instrument.")
    else:
        fig = go.Figure()
        fig.add_trace(go.Candlestick(x=candles["candle_minute"], open=candles["open_price"],
                                     high=candles["high_price"], low=candles["low_price"],
                                     close=candles["close_price"], name="1-min"))
        fig.add_trace(go.Scatter(x=candles["candle_minute"], y=candles["vwap_at_close"],
                                 name="VWAP", line={"width": 1.5, "dash": "dot"}))
        fig.update_layout(height=430, margin={"l": 10, "r": 10, "t": 30, "b": 10},
                          xaxis_rangeslider_visible=False, title=f"{symbol} · 1-minute candles")
        st.plotly_chart(fig, width="stretch")
        st.bar_chart(candles.set_index("candle_minute")["minute_volume"], height=150)

with right:
    st.subheader("What happened today")
    sel = summary[summary["symbol"] == symbol].iloc[0]
    if table_exists("mart_ai_insights"):
        ai = query("select insight_text, generated_at, model_used from mart_ai_insights "
                   "where token = %s order by insight_hour desc limit 1", (token,))
        if not ai.empty:
            ai_row = ai.iloc[0]
            st.markdown(f"🤖 {ai_row['insight_text']}")
            st.caption(f"Generated {ai_row['generated_at']:%d %b %Y, %H:%M} IST by "
                       f"({ai_row['model_used']}). AI text can be wrong.")
    obs = query("select * from mart_observations where token = %s", (token,))
    if not obs.empty:
        o = obs.iloc[0]
        st.markdown("\n".join(f"- {o[c]}" for c in
                              ["move_label", "vwap_label", "range_label", "order_book_label"]))
    st.metric("VWAP", f"₹{sel['vwap']:,.2f}", f"{sel['pct_vs_vwap']:+.2f}% vs VWAP")
    st.metric("Day range", f"₹{sel['day_low']:,.2f} – ₹{sel['day_high']:,.2f}")
    st.metric("Intraday volatility", f"{sel['intraday_volatility_pct']:.2f}%")

st.divider()
st.subheader("All instruments")
st.dataframe(
    summary[["symbol", "sector", "last_price", "change_pct", "pct_vs_vwap", "range_position",
             "day_volume", "buy_sell_qty_ratio", "intraday_volatility_pct"]],
    width="stretch", hide_index=True,
)