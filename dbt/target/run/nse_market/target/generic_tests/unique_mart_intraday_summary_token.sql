
    
    select
      count(*) as failures,
      count(*) != 0 as should_warn,
      count(*) != 0 as should_error
    from (
      
    
  
    
    

select
    token as unique_field,
    count(*) as n_records

from MARKET_DB.ANALYTICS.mart_intraday_summary
where token is not null
group by token
having count(*) > 1



  
  
      
    ) dbt_internal_test