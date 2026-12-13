
    
    select
      count(*) as failures,
      count(*) != 0 as should_warn,
      count(*) != 0 as should_error
    from (
      
    
  -- Singular test: a candle's high must be >= its open, close and low. Returns the bad rows.
select *
from MARKET_DB.ANALYTICS.int_candles_1m
where high_price < low_price
   or high_price < open_price
   or high_price < close_price
   or low_price  > open_price
   or low_price  > close_price
  
  
      
    ) dbt_internal_test