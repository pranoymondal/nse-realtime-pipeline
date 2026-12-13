
    
    

select
    event_id as unique_field,
    count(*) as n_records

from MARKET_DB.ANALYTICS.stg_market_ticks
where event_id is not null
group by event_id
having count(*) > 1


