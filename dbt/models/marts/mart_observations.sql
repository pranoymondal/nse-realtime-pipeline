{{ config(materialized='view') }}

-- Rule-based, DESCRIPTIVE labels. Free fallback when Cortex is off. Never says buy/sell.
select
    token,
    symbol,
    trade_date,
    last_price,
    change_pct,
    case
        when change_pct >=  2   then 'Strong up day (+' || change_pct || '%)'
        when change_pct >=  0.5 then 'Up modestly (+' || change_pct || '%)'
        when change_pct <= -2   then 'Strong down day (' || change_pct || '%)'
        when change_pct <= -0.5 then 'Down modestly (' || change_pct || '%)'
        else 'Roughly flat (' || change_pct || '%)'
    end                                                         as move_label,
    case
        when pct_vs_vwap > 0.3  then 'Trading above VWAP'
        when pct_vs_vwap < -0.3 then 'Trading below VWAP'
        else 'Near VWAP'
    end                                                         as vwap_label,
    case
        when range_position >= 0.9 then 'Near day high'
        when range_position <= 0.1 then 'Near day low'
        else 'Mid-range'
    end                                                         as range_label,
    case
        when buy_sell_qty_ratio >= 1.5 then 'Pending buy quantity dominates'
        when buy_sell_qty_ratio <= 0.67 then 'Pending sell quantity dominates'
        else 'Order book balanced'
    end                                                         as order_book_label,
    refreshed_at
from {{ ref('mart_intraday_summary') }}