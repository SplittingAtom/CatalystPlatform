-- Final constructors championship (official points) plus season stats.
WITH final AS (
  SELECT team_name, position_current AS position, points_current AS points
  FROM f1.openf1_raw.championship_teams c JOIN f1.openf1_raw.sessions s ON c.session_key = s.session_key
  QUALIFY ROW_NUMBER() OVER (PARTITION BY c.team_name ORDER BY s.date_start DESC) = 1
),
results AS (
  SELECT d.team_name,
         count(*) FILTER (WHERE s.session_name = 'Race' AND sr.position = '1') AS wins,
         count(*) FILTER (WHERE s.session_name = 'Race' AND TRY_CAST(sr.position AS INTEGER) <= 3) AS podiums,
         count(*) FILTER (WHERE s.session_name = 'Race' AND (sr.dnf OR sr.dns OR sr.dsq)) AS dnfs,
         count(*) FILTER (WHERE s.session_name = 'Race' AND TRY_CAST(sr.position AS INTEGER) <= 10) AS points_finishes
  FROM f1.openf1_raw.session_result sr
  JOIN f1.openf1_raw.sessions s ON sr.session_key = s.session_key
  JOIN f1.openf1_raw.drivers d ON d.session_key = sr.session_key AND d.driver_number = sr.driver_number
  WHERE s.session_name IN ('Race', 'Sprint')
  GROUP BY d.team_name
)
SELECT f.position, f.team_name AS team, f.points, r.wins, r.podiums, r.points_finishes, r.dnfs
FROM final f LEFT JOIN results r ON r.team_name = f.team_name
ORDER BY f.position
