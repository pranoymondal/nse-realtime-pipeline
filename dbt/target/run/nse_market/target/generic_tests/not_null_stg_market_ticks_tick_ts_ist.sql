
    
    select
      count(*) as failures,
      count(*) != 0 as should_warn,
      count(*) != 0 as should_error
    from (
      
    
  
    
    



select tick_ts_ist
from MARKET_DB.ANALYTICS.stg_market_ticks
where tick_ts_ist is null



  
  
      
    ) dbt_internal_test