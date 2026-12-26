-- One row per driver per Grand Prix and Sprint, with grid, finish, status and points.
WITH rounds AS (
  SELECT meeting_key, meeting_name, circuit_short_name, country_name,
         ROW_NUMBER() OVER (ORDER BY date_start) AS round
  FROM f1.openf1_raw.meetings
  WHERE NOT is_cancelled AND meeting_name NOT LIKE '%Testing%'
),
grid AS (
  SELECT g.meeting_key, s.session_name, g.driver_number, g.position AS grid_position
  FROM f1.openf1_raw.starting_grid g
  JOIN f1.openf1_raw.sessions s ON g.session_key = s.session_key
)
SELECT r.round, r.meeting_name, r.circuit_short_name AS circuit, r.country_name,
       CAST(s.date_start AS DATE) AS session_date, s.session_name,
       TRY_CAST(sr.position AS INTEGER) AS finish_position,
       CASE WHEN sr.dsq THEN 'DSQ' WHEN sr.dns THEN 'DNS' WHEN sr.dnf THEN 'DNF'
            WHEN TRY_CAST(sr.position AS INTEGER) IS NULL THEN coalesce(sr.position, 'NC')
            ELSE 'Finished' END AS status,
       sr.driver_number, d.full_name AS driver, d.name_acronym AS driver_code, d.team_name AS team,
       g.grid_position,
       g.grid_position - TRY_CAST(sr.position AS INTEGER) AS positions_gained,
       coalesce(sr.points, 0) AS points,
       sr.number_of_laps AS laps,
       TRY_CAST(sr.duration AS DOUBLE) AS race_time_s,
       trim(sr.gap_to_leader, '"') AS gap_to_leader,
       sr.meeting_key, sr.session_key
FROM f1.openf1_raw.session_result sr
JOIN f1.openf1_raw.sessions s ON sr.session_key = s.session_key
JOIN rounds r ON sr.meeting_key = r.meeting_key
LEFT JOIN f1.openf1_raw.drivers d
  ON d.session_key = sr.session_key AND d.driver_number = sr.driver_number
LEFT JOIN grid g
  ON g.meeting_key = sr.meeting_key AND g.driver_number = sr.driver_number
 AND g.session_name = CASE s.session_name WHEN 'Race' THEN 'Qualifying' ELSE 'Sprint Qualifying' END
WHERE s.session_name IN ('Race', 'Sprint')
