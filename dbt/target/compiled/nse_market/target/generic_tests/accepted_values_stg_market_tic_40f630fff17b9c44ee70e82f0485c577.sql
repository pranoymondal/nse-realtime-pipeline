
    
    

with all_values as (

    select
        exchange as value_field,
        count(*) as n_records

    from MARKET_DB.ANALYTICS.stg_market_ticks
    group by exchange

)

select *
from all_values
where value_field not in (
    'NSE','BSE','NFO','BFO','MCX'
)


