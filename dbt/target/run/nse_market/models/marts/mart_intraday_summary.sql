
  
    



create or replace transient  table MARKET_DB.ANALYTICS.mart_intraday_summary
    
    
    
    
    as (

with latest_day as (
    select token, max(trade_date) as trade_date
    from MARKET_DB.ANALYTICS.int_candles_1m
    group by token
),

day_candles as (
    select c.*
    from MARKET_DB.ANALYTICS.int_candles_1m c
    join latest_day d on c.token = d.token and c.trade_date = d.trade_date
),

returns as (
    select
        *,
        close_price / nullif(lag(close_price) over (partition by token order by candle_minute), 0) - 1 as ret_1m
    from day_candles
),

agg as (
    select
        token,
        trade_date,
        any_value(symbol)                                    as feed_symbol,
        min_by(open_price, candle_minute)                    as first_price,
        max_by(close_price, candle_minute)                   as last_price,
        max(high_price)                                      as day_high,
        min(low_price)                                       as day_low,
        max_by(vwap_at_close, candle_minute)                 as vwap,
        sum(minute_volume)                                   as day_volume,
        stddev(ret_1m) * sqrt(375)                           as intraday_volatility,  -- 375 trading minutes/day
        max(candle_minute)                                   as last_candle_minute,
        count(*)                                             as minutes_traded
    from returns
    group by token, trade_date
),

last_tick as (
    select s.token,
           max_by(s.prev_close, s.tick_ts_ist)     as prev_close,
           max_by(s.total_buy_qty, s.tick_ts_ist)  as total_buy_qty,
           max_by(s.total_sell_qty, s.tick_ts_ist) as total_sell_qty,
           max(s.tick_ts_ist)                      as last_tick_ts
    from MARKET_DB.ANALYTICS.stg_market_ticks s
    join latest_day d on s.token = d.token and s.trade_date = d.trade_date
    group by s.token
)

select
    a.token,
    coalesce(i.symbol, a.feed_symbol)                                    as symbol,
    i.company_name,
    i.instrument_type,
    i.sector,
    a.trade_date,
    a.last_price,
    t.prev_close,
    round((a.last_price / nullif(t.prev_close, 0) - 1) * 100, 2)          as change_pct,
    a.day_high,
    a.day_low,
    a.vwap,
    round((a.last_price / nullif(a.vwap, 0) - 1) * 100, 2)                as pct_vs_vwap,
    -- where the price sits in today's range: 0 = at the low, 1 = at the high
    round((a.last_price - a.day_low) / nullif(a.day_high - a.day_low, 0), 2) as range_position,
    a.day_volume,
    round(t.total_buy_qty / nullif(t.total_sell_qty, 0), 2)              as buy_sell_qty_ratio,
    round(a.intraday_volatility * 100, 2)                                  as intraday_volatility_pct,
    a.minutes_traded,
    t.last_tick_ts,
    current_timestamp()                                                    as refreshed_at
from agg a
left join last_tick t on t.token = a.token
left join MARKET_DB.ANALYTICS.instruments i on i.token = a.token
    )
;



  