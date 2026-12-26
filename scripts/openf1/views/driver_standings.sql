-- Final drivers championship (official points) plus season stats.
WITH last_drivers AS (
  SELECT driver_number, full_name, name_acronym, team_name
  FROM f1.openf1_raw.drivers d JOIN f1.openf1_raw.sessions s ON d.session_key = s.session_key
  QUALIFY ROW_NUMBER() OVER (PARTITION BY d.driver_number ORDER BY s.date_start DESC) = 1
),
final AS (
  SELECT driver_number, position_current AS position, points_current AS points
  FROM f1.openf1_raw.championship_drivers c JOIN f1.openf1_raw.sessions s ON c.session_key = s.session_key
  QUALIFY ROW_NUMBER() OVER (PARTITION BY c.driver_number ORDER BY s.date_start DESC) = 1
),
results AS (
  SELECT sr.driver_number,
         count(*) FILTER (WHERE s.session_name = 'Race') AS races,
         count(*) FILTER (WHERE s.session_name = 'Race' AND sr.position = '1') AS wins,
         count(*) FILTER (WHERE s.session_name = 'Race' AND TRY_CAST(sr.position AS INTEGER) <= 3) AS podiums,
         count(*) FILTER (WHERE s.session_name = 'Race' AND (sr.dnf OR sr.dns OR sr.dsq)) AS dnfs,
         count(*) FILTER (WHERE s.session_name = 'Sprint' AND sr.position = '1') AS sprint_wins,
         sum(coalesce(sr.points, 0)) FILTER (WHERE s.session_name = 'Sprint') AS sprint_points,
         avg(TRY_CAST(sr.position AS INTEGER)) FILTER (WHERE s.session_name = 'Race') AS avg_finish
  FROM f1.openf1_raw.session_result sr
  JOIN f1.openf1_raw.sessions s ON sr.session_key = s.session_key
  WHERE s.session_name IN ('Race', 'Sprint')
  GROUP BY sr.driver_number
),
poles AS (
  SELECT sr.driver_number, count(*) AS poles
  FROM f1.openf1_raw.session_result sr
  JOIN f1.openf1_raw.sessions s ON sr.session_key = s.session_key
  WHERE s.session_name = 'Qualifying' AND sr.position = '1'
  GROUP BY sr.driver_number
)
SELECT f.position, f.driver_number, d.full_name AS driver, d.name_acronym AS driver_code,
       d.team_name AS team, f.points, r.races, r.wins, r.podiums, coalesce(p.poles, 0) AS poles,
       r.sprint_wins, r.sprint_points, r.dnfs, round(r.avg_finish, 2) AS avg_finish
FROM final f
LEFT JOIN last_drivers d ON d.driver_number = f.driver_number
LEFT JOIN results r ON r.driver_number = f.driver_number
LEFT JOIN poles p ON p.driver_number = f.driver_number
ORDER BY f.position
