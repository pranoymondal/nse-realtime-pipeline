
    
    select
      count(*) as failures,
      count(*) != 0 as should_warn,
      count(*) != 0 as should_error
    from (
      
    
  
select *
from MARKET_DB.ANALYTICS.int_candles_1m
where tick_count <= 0

  
  
      
    ) dbt_internal_test