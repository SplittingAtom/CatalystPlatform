-- One row per driver per Qualifying / Sprint Qualifying, with Q1/Q2/Q3 (SQ1-3) lap times in seconds.
WITH rounds AS (
  SELECT meeting_key, meeting_name, circuit_short_name,
         ROW_NUMBER() OVER (ORDER BY date_start) AS round
  FROM f1.openf1_raw.meetings
  WHERE NOT is_cancelled AND meeting_name NOT LIKE '%Testing%'
)
SELECT r.round, r.meeting_name, r.circuit_short_name AS circuit, s.session_name,
       TRY_CAST(sr.position AS INTEGER) AS position,
       sr.driver_number, d.full_name AS driver, d.name_acronym AS driver_code, d.team_name AS team,
       TRY_CAST(sr.duration AS DOUBLE[])[1] AS q1_s,
       TRY_CAST(sr.duration AS DOUBLE[])[2] AS q2_s,
       TRY_CAST(sr.duration AS DOUBLE[])[3] AS q3_s,
       coalesce(TRY_CAST(sr.duration AS DOUBLE[])[3], TRY_CAST(sr.duration AS DOUBLE[])[2],
                TRY_CAST(sr.duration AS DOUBLE[])[1]) AS best_s,
       sr.dns, sr.dsq, sr.meeting_key, sr.session_key
FROM f1.openf1_raw.session_result sr
JOIN f1.openf1_raw.sessions s ON sr.session_key = s.session_key
JOIN rounds r ON sr.meeting_key = r.meeting_key
LEFT JOIN f1.openf1_raw.drivers d
  ON d.session_key = sr.session_key AND d.driver_number = sr.driver_number
WHERE s.session_name IN ('Qualifying', 'Sprint Qualifying')
