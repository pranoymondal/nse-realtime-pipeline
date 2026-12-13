{{
  config(
    materialized='incremental',
    unique_key='event_id',
    incremental_strategy='merge',
    cluster_by=['trade_date', 'token'],
    on_schema_change='append_new_columns'
  )
}}

with source as (

    select
        record_content as j,
        record_metadata as m
    from {{ source('raw', 'market_ticks') }}
    {% if is_incremental() %}
    where record_content:produced_at::timestamp_tz >= (
        select dateadd(minute, -{{ var('lookback_minutes') }}, max(produced_at)) from {{ this }}
    )
    {% endif %}

),

typed as (

    select
        j:event_id::varchar                         as event_id,
        j:source::varchar                           as source_system,
        j:exchange::varchar                         as exchange,
        j:token::varchar                            as token,
        j:symbol::varchar                           as symbol,
        j:ltp::number(18, 2)                        as last_price,
        j:ltq::number(18, 0)                        as last_qty,
        j:avg_price::number(18, 2)                  as vwap,
        j:volume::number(18, 0)                     as day_volume,
        j:total_buy_qty::number(18, 0)              as total_buy_qty,
        j:total_sell_qty::number(18, 0)             as total_sell_qty,
        j:open::number(18, 2)                       as day_open,
        j:high::number(18, 2)                       as day_high,
        j:low::number(18, 2)                        as day_low,
        j:prev_close::number(18, 2)                 as prev_close,
        j:seq::number(38, 0)                        as exchange_seq,
        -- exchange timestamp is epoch milliseconds (UTC) -> India wall-clock time
        convert_timezone('UTC', 'Asia/Kolkata',
            to_timestamp_ntz(j:exchange_ts::number, 3))      as tick_ts_ist,
        j:produced_at::timestamp_tz                 as produced_at,
        m:partition::number                         as kafka_partition,
        m:offset::number                            as kafka_offset,
        current_timestamp()                         as dbt_loaded_at
    from source

)

select
    *,
    to_date(tick_ts_ist) as trade_date
from typed
where event_id is not null
  and last_price > 0
-- dedup inside the batch itself
qualify row_number() over (partition by event_id order by produced_at desc) = 1