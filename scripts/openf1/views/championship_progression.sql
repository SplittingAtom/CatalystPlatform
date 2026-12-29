-- Drivers championship position and points after each round (for season-progression charts).
WITH rounds AS (
  SELECT meeting_key, meeting_name, ROW_NUMBER() OVER (ORDER BY date_start) AS round
  FROM f1.openf1_raw.meetings
  WHERE NOT is_cancelled AND meeting_name NOT LIKE '%Testing%'
),
after_round AS (
  SELECT c.*
  FROM f1.openf1_raw.championship_drivers c JOIN f1.openf1_raw.sessions s ON c.session_key = s.session_key
  QUALIFY ROW_NUMBER() OVER (PARTITION BY c.meeting_key, c.driver_number ORDER BY s.date_start DESC) = 1
),
names AS (
  SELECT DISTINCT ON (driver_number) driver_number, full_name, name_acronym, team_name
  FROM f1.openf1_raw.drivers ORDER BY driver_number, session_key DESC
)
SELECT r.round, r.meeting_name, a.driver_number, n.full_name AS driver, n.name_acronym AS driver_code,
       n.team_name AS team, a.position_current AS position, a.points_current AS points,
       a.points_current - a.points_start AS points_this_round
FROM after_round a
JOIN rounds r ON r.meeting_key = a.meeting_key
LEFT JOIN names n ON n.driver_number = a.driver_number
ORDER BY r.round, a.position_current
