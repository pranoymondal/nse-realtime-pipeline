
    
    select
      count(*) as failures,
      count(*) != 0 as should_warn,
      count(*) != 0 as should_error
    from (
      
    
  
    
    



select last_price
from MARKET_DB.ANALYTICS.stg_market_ticks
where last_price is null



  
  
      
    ) dbt_internal_test