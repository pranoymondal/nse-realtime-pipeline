"""
NSE market dashboard (Streamlit) - reads ONLY the dbt marts in Snowflake, read-only role.

Credentials come from (in order):
  1. st.secrets["snowflake"]      -> Streamlit Community Cloud / .streamlit/secrets.toml
  2. environment variables + key file  -> docker compose
"""
import json
import os
from datetime import datetime
from datetime import time as dtime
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


LIVE_SECONDS = int(os.getenv("LIVE_REFRESH_SECONDS", "15"))   # how often the live cards refresh


def _run_query(sql: str, params: tuple = ()) -> pd.DataFrame:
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


@st.cache_data(ttl=60, show_spinner=False)  # dbt marts: at most one query per minute per query text
def query(sql: str, params: tuple = ()) -> pd.DataFrame:
    return _run_query(sql, params)


@st.cache_data(ttl=LIVE_SECONDS - 2, show_spinner=False)  # live view: shared by all viewers
def query_live(sql: str, params: tuple = ()) -> pd.DataFrame:
    return _run_query(sql, params)


def market_open_now() -> bool:
    now = datetime.now(IST)
    return now.weekday() < 5 and dtime(9, 15) <= now.time() <= dtime(15, 35)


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

refreshed = pd.to_datetime(summary["refreshed_at_ist"]).max()    # when dbt last rebuilt the marts
refreshed_txt = "n/a" if pd.isna(refreshed) else f"{refreshed:%d %b %Y, %H:%M:%S} IST"
HAS_LIVE = table_exists("mart_live_quotes")

auto = st.toggle(f"Live auto-refresh (every {LIVE_SECONDS} s)", value=market_open_now(),
                 help="Reads the newest ticks straight from Snowflake. Keeps the warehouse "
                      "running while the page is open, so it is off outside market hours.")


@st.fragment(run_every=LIVE_SECONDS if auto else None)
def live_section():
    """Freshness banner + price cards. Re-runs on its own every LIVE_SECONDS (only this part)."""
    if HAS_LIVE:
        live = query_live("select * from mart_live_quotes order by instrument_type desc, symbol")
    else:
        live = summary                       # dbt has not created the live view yet
    if live.empty:
        live = summary

    now_ist = datetime.now(IST).replace(tzinfo=None)
    last_tick = pd.to_datetime(live["last_tick_ts"]).max()
    if pd.isna(last_tick):
        last_tick = pd.Timestamp(now_ist)
    age_min = (now_ist - last_tick).total_seconds() / 60

    col_a, col_b = st.columns([3, 1])
    col_a.markdown(
        f"**Last market tick:** {last_tick:%d %b %Y, %H:%M:%S} IST  \n"
        f"**Prices updated:** {now_ist:%d %b %Y, %H:%M:%S} IST "
        f"({'live view' if HAS_LIVE else 'dbt marts'})  \n"
        f"**Charts and analytics (dbt refresh):** {refreshed_txt}"
    )
    if age_min > 20:
        col_b.warning(f"Data is {age_min:,.0f} min old")
    else:
        col_b.success("Live")
    if col_b.button("↻ Refresh"):
        query.clear()
        query_live.clear()
        st.rerun()

    cols = st.columns(4)
    for i, row in live.reset_index(drop=True).iterrows():
        with cols[i % 4]:
            st.metric(label=row["symbol"],
                      value=f"₹{row['last_price']:,.2f}",
                      delta=None if pd.isna(row["change_pct"]) else f"{row['change_pct']:+.2f}%")


live_section()

st.divider()
left, right = st.columns([2, 1])

with left:
    symbol = st.selectbox("Instrument", summary["symbol"].tolist())
    token = summary.loc[summary["symbol"] == symbol, "token"].iloc[0]
    # interval -> (minutes per candle, trading days to show)
    INTERVALS = {"1 minute": (1, 1), "15 minutes": (15, 5), "1 hour": (60, 20)}
    interval = st.radio("Interval", list(INTERVALS), horizontal=True, index=0)
    bar_min, days = INTERVALS[interval]

    # Candles are rolled up from the 1-minute candles. Shifting by 15 minutes before slicing makes
    # hourly candles start at 09:15, 10:15, ... like on NSE charts (15-min ones line up either way).
    candles = query(f"""
        with c as (
            select *, dense_rank() over (order by trade_date desc) as day_rank
            from int_candles_1m
            where token = %s and trade_date >= dateadd(day, -45, current_date())
        )
        select dateadd(minute, 15, time_slice(dateadd(minute, -15, candle_minute), {bar_min}, 'MINUTE'))
                                                     as bar_start,
               min_by(open_price, candle_minute)     as open_price,
               max(high_price)                       as high_price,
               min(low_price)                        as low_price,
               max_by(close_price, candle_minute)    as close_price,
               sum(minute_volume)                    as volume,
               max_by(vwap_at_close, candle_minute)  as vwap
        from c
        where day_rank <= {days}
        group by 1
        order by 1""", (token,))

    if candles.empty:
        st.info("No candles yet for this instrument.")
    else:
        candles["bar_start"] = pd.to_datetime(candles["bar_start"])
        # Live tail: move the newest candle to the latest tick, so the chart does not wait for dbt
        if HAS_LIVE:
            lq = query_live("select last_price, last_tick_ts from mart_live_quotes where token = %s", (token,))
            if not lq.empty and pd.notna(lq.iloc[0]["last_tick_ts"]):
                px = float(lq.iloc[0]["last_price"])
                ts = pd.to_datetime(lq.iloc[0]["last_tick_ts"])
                last = candles.index[-1]
                bar_end = candles.at[last, "bar_start"] + pd.Timedelta(minutes=bar_min)
                if candles.at[last, "bar_start"] <= ts < bar_end:
                    candles.at[last, "close_price"] = px
                    candles.at[last, "high_price"] = max(candles.at[last, "high_price"], px)
                    candles.at[last, "low_price"] = min(candles.at[last, "low_price"], px)
                elif ts >= bar_end and ts.date() == candles.at[last, "bar_start"].date():
                    start = pd.Timestamp("1970-01-01") + ((ts - pd.Timedelta(minutes=15) - pd.Timestamp("1970-01-01"))
                                                         // pd.Timedelta(minutes=bar_min)) * pd.Timedelta(minutes=bar_min) \
                        + pd.Timedelta(minutes=15)
                    candles.loc[len(candles)] = {"bar_start": start, "open_price": px, "high_price": px,
                                                 "low_price": px, "close_price": px, "volume": 0,
                                                 "vwap": candles.at[last, "vwap"]}

        fig = go.Figure()
        fig.add_trace(go.Candlestick(x=candles["bar_start"], open=candles["open_price"],
                                     high=candles["high_price"], low=candles["low_price"],
                                     close=candles["close_price"], name=interval))
        fig.add_trace(go.Scatter(x=candles["bar_start"], y=candles["vwap"],
                                 name="VWAP", line={"width": 1.5, "dash": "dot"}))
        fig.update_layout(height=430, margin={"l": 10, "r": 10, "t": 30, "b": 10},
                          xaxis_rangeslider_visible=False,
                          title=f"{symbol} · {interval} candles · last {days} trading day{'s' if days > 1 else ''}")
        # hide nights and weekends so the candles sit next to each other
        fig.update_xaxes(rangebreaks=[{"bounds": ["sat", "mon"]},
                                      {"bounds": [15.5, 9.25], "pattern": "hour"}])
        st.plotly_chart(fig, width="stretch")
        st.bar_chart(candles.set_index("bar_start")["volume"], height=150)
        st.caption("History comes from dbt (every 5 min); the newest candle follows the live price.")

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


@st.fragment(run_every=LIVE_SECONDS if auto else None)
def all_instruments():
    """Analytics from dbt + the latest price and its time from the live view (refreshes with the cards)."""
    table = summary.copy()
    table["price_time"] = pd.to_datetime(table["last_tick_ts"])
    if HAS_LIVE:
        live = query_live("select token, last_price, change_pct, last_tick_ts from mart_live_quotes")
        if not live.empty:
            live = live[["token", "last_price", "change_pct", "last_tick_ts"]]
            live = live.rename(columns={"last_price": "live_price", "change_pct": "live_change_pct",
                                        "last_tick_ts": "live_tick_ts"})
            table = table.merge(live, on="token", how="left")
            has = table["live_price"].notna()
            table.loc[has, "last_price"] = table.loc[has, "live_price"]
            table.loc[has, "change_pct"] = table.loc[has, "live_change_pct"]
            table.loc[has, "price_time"] = pd.to_datetime(table.loc[has, "live_tick_ts"])

    # How old is each price? price_time is the EXCHANGE timestamp carried in the tick itself
    # (exchange_ts from Angel One), not the time our pipeline or Snowflake received it.
    now_ist = pd.Timestamp(datetime.now(IST).replace(tzinfo=None))
    age_s = (now_ist - table["price_time"]).dt.total_seconds()

    def fmt_age(sec):
        if pd.isna(sec):
            return "no data"
        sec = max(sec, 0)
        if sec < 60:
            return f"{sec:.0f} s ago"
        if sec < 3600:
            return f"{sec / 60:.0f} min ago"
        if sec < 86400:
            return f"{sec / 3600:.1f} h ago"
        return f"{sec / 86400:.0f} d ago"

    def status(sec):
        if pd.isna(sec):
            return "⚪ No data"
        if not market_open_now():
            return "⚪ Market closed"
        return "🟢 Live" if sec <= 120 else ("🟡 Delayed" if sec <= 1200 else "🔴 Stale")

    table["data_age"] = age_s.map(fmt_age)
    table["status"] = age_s.map(status)

    st.dataframe(
        table[["symbol", "last_price", "price_time", "data_age", "status", "change_pct", "sector",
               "pct_vs_vwap", "range_position",
               "day_volume", "buy_sell_qty_ratio", "intraday_volatility_pct"]],
        width="stretch", hide_index=True,
        column_config={
            "last_price": st.column_config.NumberColumn("Price (₹)", format="%.2f"),
            "price_time": st.column_config.DatetimeColumn("Price time (IST, exchange)",
                                                          format="DD MMM YYYY, HH:mm:ss"),
            "data_age": st.column_config.TextColumn("Age"),
            "status": st.column_config.TextColumn("Status"),
            "change_pct": st.column_config.NumberColumn("Change %", format="%.2f"),
        },
    )
    st.caption(f"Checked at {now_ist:%d %b %Y, %H:%M:%S} IST. Price time is the exchange's own timestamp on the "
               "latest tick, so you can compare it with your broker app. Status during market hours: 🟢 under 2 min "
               "old, 🟡 under 20 min, 🔴 older. Price, change % and price time are live; the other columns come "
               "from dbt (every 5 min).")


all_instruments()

# ----------------------------------------------------------------------------- signals (local only)
# Shown only where SHOW_SIGNALS=true (your local .env). The shared Streamlit Cloud app does not
# set it, so other viewers never see signals - sharing recommendations needs SEBI registration.
if os.getenv("SHOW_SIGNALS", "false").lower() == "true" and table_exists("mart_signals"):
    st.divider()
    st.subheader("Signals · 5-minute bars (personal use)")
    st.caption("Rule-based technical signals, rebuilt with every dbt run. They are rules, not predictions: "
               "check the backtest below before trusting any of them.")

    sig = query("""
        select symbol, setup, bullish_score, bearish_score, close_price, pct_vs_vwap, rsi_14,
               sma_9, sma_21, volume_ratio, sma_cross_up, sma_cross_down,
               orb_breakout_up, orb_breakdown, volume_spike,
               convert_timezone('Asia/Kolkata', refreshed_at)::timestamp_ntz as refreshed_at_ist,
               bar_start
        from mart_signals
        order by bullish_score - bearish_score desc, symbol""")
    if sig.empty:
        st.info("No signals yet - they appear after the first dbt run with today's candles.")
    else:
        c1, c2, c3 = st.columns(3)
        c1.metric("Bullish setups", int((sig["setup"] == "Bullish setup").sum()))
        c2.metric("Bearish setups", int((sig["setup"] == "Bearish setup").sum()))
        c3.metric("Latest 5-min bar", f"{pd.to_datetime(sig['bar_start']).max():%H:%M} IST")

        pick = st.radio("Show", ["All", "Bullish setup", "Bearish setup", "Neutral"], horizontal=True)
        view = sig if pick == "All" else sig[sig["setup"] == pick]
        st.dataframe(
            view.drop(columns=["refreshed_at_ist", "bar_start"]),
            width="stretch", hide_index=True,
            column_config={
                "bullish_score": st.column_config.ProgressColumn("Bullish (0-5)", min_value=0, max_value=5,
                                                                 format="%d"),
                "bearish_score": st.column_config.ProgressColumn("Bearish (0-5)", min_value=0, max_value=5,
                                                                 format="%d"),
                "pct_vs_vwap": st.column_config.NumberColumn("% vs VWAP", format="%.2f"),
                "rsi_14": st.column_config.NumberColumn("RSI 14", format="%.1f"),
                "volume_ratio": st.column_config.NumberColumn("Vol ratio", format="%.2f"),
            },
        )
        st.caption("Score = how many conditions hold on the latest bar. Bullish: above VWAP, SMA 9 > SMA 21, "
                   "RSI 55-70, above the opening range, volume spike on an up bar. Bearish: the mirror image. "
                   "The newest bar may still be forming.")

    if table_exists("mart_signal_backtest"):
        with st.expander("Backtest: what happened 30 / 60 minutes after each signal (past days)"):
            bt = query("select * exclude (refreshed_at) from mart_signal_backtest order by signal")
            if bt.empty:
                st.info("Needs at least one full past trading day of data.")
            else:
                st.dataframe(bt, width="stretch", hide_index=True)
                st.caption("Hit rate = % of times price moved the expected way. Around 50% is a coin toss. "
                           "Fewer than ~100 occurrences or a few days of data is too little to judge.")

# ----------------------------------------------------------------------------- multi-timeframe engine (local only)
TF_ORDER = ["Daily", "Weekly", "Monthly", "3 Month", "12 Month", "4 Hour", "1 Hour", "15 Minute", "5 Minute"]

if os.getenv("SHOW_SIGNALS", "false").lower() == "true" and table_exists("mtf_result"):
    st.divider()
    st.subheader("Multi-timeframe rule engine (personal use)")
    res_all = query("select * from mtf_result order by recommendation, match_pct desc nulls last, symbol")
    if res_all.empty:
        st.info("The engine has not written results yet.")
    else:
        run_at = pd.to_datetime(res_all["run_at_ist"]).max()
        req = float(res_all["match_required"].iloc[0])
        st.caption(f"Engine run: {run_at:%d %b %Y, %H:%M:%S} IST · MATCH_REQUIRED = {req:.0%} · "
                   "Match % is rule agreement, not the probability of profit.")
        c1, c2, c3 = st.columns(3)
        c1.metric("BUY", int((res_all["recommendation"] == "BUY").sum()))
        c2.metric("SELL", int((res_all["recommendation"] == "SELL").sum()))
        c3.metric("NO TRADE", int((res_all["recommendation"] == "NO TRADE").sum()))
        st.dataframe(res_all[["symbol", "recommendation", "higher_tf_gate", "intraday", "direction",
                              "matched", "available", "match_pct", "failed_timeframes"]],
                     width="stretch", hide_index=True,
                     column_config={"match_pct": st.column_config.NumberColumn("Match %", format="%.1f"),
                                    "direction": st.column_config.TextColumn("Stronger side")})

        mtf_symbol = st.selectbox("Details for", res_all["symbol"].tolist(), key="mtf_symbol")
        mtf_token = res_all.loc[res_all["symbol"] == mtf_symbol, "token"].iloc[0]
        chk = query("select * from mtf_checks where token = %s", (mtf_token,))
        tfr = query("select * from mtf_timeframes where token = %s", (mtf_token,))
        fin = res_all[res_all["token"] == mtf_token].iloc[0]

        st.markdown("**A. Checks** - result (value used), last closed candle per timeframe")
        chk["cell"] = chk["result"] + " (" + chk["value_used"].fillna("") + ")"
        a = chk.pivot_table(index=["check_no", "check_name"], columns="timeframe", values="cell", aggfunc="first")
        a = a.reindex(columns=[t for t in TF_ORDER if t in a.columns]).reset_index(level=0, drop=True)
        st.dataframe(a, width="stretch")

        st.markdown("**B. Summary** and **C. nearest support / resistance**")
        tfr["order"] = tfr["timeframe"].map({t: i for i, t in enumerate(TF_ORDER)})
        b = tfr.sort_values("order")
        b["match"] = b.apply(lambda r: "" if pd.isna(r["buy_pct"]) else
                             f"BUY {r['buy_pct']:.0f}% / SELL {r['sell_pct']:.0f}%", axis=1)
        st.dataframe(b[["timeframe", "candle_ts", "buy", "sell", "neutral", "na", "match", "stoch_k",
                        "stoch_filter", "signal", "support", "resistance"]],
                     width="stretch", hide_index=True,
                     column_config={"candle_ts": st.column_config.DatetimeColumn("Last closed candle",
                                                                                 format="DD MMM YYYY HH:mm"),
                                    "support": st.column_config.NumberColumn(format="%.2f"),
                                    "resistance": st.column_config.NumberColumn(format="%.2f")})

        st.markdown("**D. Final result**")
        side = fin["recommendation"] if fin["recommendation"] != "NO TRADE" else f"{fin['direction']} (stronger side)"
        st.markdown(
            f"- **Recommendation:** {fin['recommendation']}\n"
            f"- **Higher timeframe gate:** {fin['higher_tf_gate']}"
            + (f" - failed: {fin['failed_timeframes']}" if fin["failed_timeframes"] else "") + "\n"
            f"- **Intraday:** {fin['intraday']}\n"
            f"- **Total matched:** {fin['matched']} of {fin['available']} available checks "
            f"({fin['match_pct']}%) in the {side} direction"
            + (f"\n- **Note:** {fin['note']}" if fin["note"] else ""))
        with st.expander("Checks that disagreed / data missing or excluded"):
            st.write("**Disagreed:**", ", ".join(json.loads(fin["disagreed"])) or "none")
            st.write("**Missing or excluded:**", ", ".join(json.loads(fin["missing"])) or "none")
