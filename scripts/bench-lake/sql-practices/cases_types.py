CASES = [
 {"id":"types.ctas_unsigned","engines":["default"],"reps":1,"endpoint":"/query/ctas","extra":{"target_table":"sqlbench.trips.types_probe","mode":"create"},
  "sql":"SELECT player_id, count(hr) AS n_count, hash(player_id) AS h_ubigint, CAST(7 AS UINTEGER) AS u32, CAST(hash(player_id) % 1000 AS BIGINT) AS h_cast FROM mlb.lahman.batting GROUP BY player_id"},
 {"id":"types.df_read_gold_own","engines":["datafusion"],"reps":1,"sql":"SELECT sum(trips) AS t FROM sqlbench.trips.zone_daily_from_silver"},
]
