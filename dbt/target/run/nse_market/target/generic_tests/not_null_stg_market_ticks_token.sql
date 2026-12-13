
    
    select
      count(*) as failures,
      count(*) != 0 as should_warn,
      count(*) != 0 as should_error
    from (
      
    
  
    
    



select token
from MARKET_DB.ANALYTICS.stg_market_ticks
where token is null



  
  
      
    ) dbt_internal_test