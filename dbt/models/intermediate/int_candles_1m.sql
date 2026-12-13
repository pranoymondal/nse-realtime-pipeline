{{
  config(
    materialized='incremental',
    unique_key=['token', 'candle_minute'],
    incremental_strategy='merge',
    cluster_by=['trade_date']
  )
}}

{% set lookback = var('lookback_minutes') %}

with ticks as (

    select * from {{ ref('stg_market_ticks') }}
    {% if is_incremental() %}
    -- read one extra minute so LAG() for the first kept minute has a predecessor
    where tick_ts_ist >= (select dateadd(minute, -{{ lookback + 1 }}, max(candle_minute)) from {{ this }})
    {% endif %}

),

candles as (

    select
        token,
        any_value(symbol)                                          as symbol,
        trade_date,
        date_trunc('minute', tick_ts_ist)                          as candle_minute,
        min_by(last_price, tick_ts_ist)                            as open_price,
        max(last_price)                                            as high_price,
        min(last_price)                                            as low_price,
        max_by(last_price, tick_ts_ist)                            as close_price,
        max(day_volume)                                            as day_volume_at_close,
        max_by(vwap, tick_ts_ist)                                  as vwap_at_close,
        count(*)                                                   as tick_count
    from ticks
    group by token, trade_date, date_trunc('minute', tick_ts_ist)

),

with_volume as (

    -- the feed's volume is cumulative for the day -> minute volume = difference
    select
        *,
        day_volume_at_close - coalesce(
            lag(day_volume_at_close) over (partition by token, trade_date order by candle_minute),
            0
        ) as minute_volume
    from candles

)

select * from with_volume
{% if is_incremental() %}
where candle_minute >= (select dateadd(minute, -{{ lookback }}, max(candle_minute)) from {{ this }})
{% endif %}