
    
    

select
    token as unique_field,
    count(*) as n_records

from MARKET_DB.ANALYTICS.mart_intraday_summary
where token is not null
group by token
having count(*) > 1


