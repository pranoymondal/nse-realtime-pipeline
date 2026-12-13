
    
    select
      count(*) as failures,
      count(*) != 0 as should_warn,
      count(*) != 0 as should_error
    from (
      
    
  
select token, candle_minute, count(*) as n
from MARKET_DB.ANALYTICS.int_candles_1m
group by token, candle_minute
having count(*) > 1

  
  
      
    ) dbt_internal_test