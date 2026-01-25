# MLB Public SQL Gists Creation

## Summary

Created 8 public SQL gists for MLB historical data analytics, suitable for use in the BI module for creating charts and visualizations.

**Date**: 2026-01-22
**User**: admin@splittingatom.com (created via claude@splittingatom.com test account)
**Folder**: MLB (using `folder-mlb` tag)

## Created Gists

### 1. Top 10 All-Time Home Run Leaders
**Description**: Career home run leaders across all MLB history. Great for bar charts showing all-time greats.
**Tags**: folder-mlb, mlb, home-runs, career-stats, leaders
**Best Chart**: Bar chart

```sql
-- Top 10 All-Time Home Run Leaders
-- Shows career HR totals for the greatest power hitters
SELECT
    p.name_first || ' ' || p.name_last AS player_name,
    SUM(b.hr) AS career_hrs,
    COUNT(DISTINCT b.year_id) AS seasons_played,
    MIN(b.year_id) AS first_season,
    MAX(b.year_id) AS last_season
FROM baseball.mlb_historical.batting b
JOIN baseball.mlb_historical.people p ON b.player_id = p.player_id
GROUP BY b.player_id, p.name_first, p.name_last
HAVING SUM(b.hr) > 0
ORDER BY career_hrs DESC
LIMIT 10
```

### 2. Team Home Runs by Season
**Description**: Total home runs by team for each season. Perfect for comparing team power across years.
**Tags**: folder-mlb, mlb, home-runs, teams, seasonal
**Best Chart**: Grouped bar chart / Heatmap

```sql
-- Team Home Runs by Season
-- Shows total HR by team per year for team comparisons
SELECT
    year_id,
    team_id,
    SUM(hr) AS team_hrs,
    SUM(ab) AS team_abs,
    ROUND(SUM(hr) * 1.0 / NULLIF(SUM(ab), 0) * 100, 2) AS hr_rate_pct
FROM baseball.mlb_historical.batting
WHERE year_id >= 1950
GROUP BY year_id, team_id
ORDER BY year_id DESC, team_hrs DESC
```

### 3. Top 10 Career Stolen Base Leaders
**Description**: All-time stolen base leaders. Ideal for showing the fastest players in MLB history.
**Tags**: folder-mlb, mlb, stolen-bases, career-stats, speed
**Best Chart**: Bar chart

```sql
-- Top 10 Career Stolen Base Leaders
-- The fastest players in MLB history
SELECT
    p.name_first || ' ' || p.name_last AS player_name,
    SUM(b.sb) AS career_sb,
    COUNT(DISTINCT b.year_id) AS seasons_played,
    ROUND(SUM(b.sb) * 1.0 / COUNT(DISTINCT b.year_id), 1) AS sb_per_season
FROM baseball.mlb_historical.batting b
JOIN baseball.mlb_historical.people p ON b.player_id = p.player_id
GROUP BY b.player_id, p.name_first, p.name_last
HAVING SUM(b.sb) > 0
ORDER BY career_sb DESC
LIMIT 10
```

### 4. 30-30 Club - Power and Speed
**Description**: Seasons where a player hit 30+ HRs and stole 30+ bases. Elite combination of power and speed.
**Tags**: folder-mlb, mlb, home-runs, stolen-bases, elite
**Best Chart**: Table / Scatter plot

```sql
-- 30-30 Club: Power and Speed
-- Players with 30+ HRs and 30+ SBs in a single season
SELECT
    p.name_first || ' ' || p.name_last AS player_name,
    b.year_id,
    b.team_id,
    b.hr AS home_runs,
    b.sb AS stolen_bases,
    b.h AS hits,
    b.rbi
FROM baseball.mlb_historical.batting b
JOIN baseball.mlb_historical.people p ON b.player_id = p.player_id
WHERE b.hr >= 30 AND b.sb >= 30
ORDER BY b.year_id DESC, b.hr + b.sb DESC
```

### 5. League Batting Average by Decade
**Description**: Historical batting average trends by decade. Great for line charts showing the evolution of hitting.
**Tags**: folder-mlb, mlb, batting-average, historical, trends
**Best Chart**: Line chart

```sql
-- League Batting Average by Decade
-- Shows how hitting has evolved over MLB history
SELECT
    (year_id / 10) * 10 AS decade,
    COUNT(DISTINCT player_id) AS total_players,
    SUM(h) AS total_hits,
    SUM(ab) AS total_abs,
    ROUND(SUM(h) * 1.0 / NULLIF(SUM(ab), 0), 3) AS league_avg
FROM baseball.mlb_historical.batting
WHERE ab > 0
GROUP BY (year_id / 10) * 10
ORDER BY decade
```

### 6. Top 25 Single Season RBI Leaders
**Description**: Greatest RBI seasons in MLB history. Perfect for comparing clutch hitting performances.
**Tags**: folder-mlb, mlb, rbi, single-season, records
**Best Chart**: Bar chart

```sql
-- Top 25 Single Season RBI Leaders
-- The most productive seasons in run production
SELECT
    p.name_first || ' ' || p.name_last AS player_name,
    b.year_id,
    b.team_id,
    b.rbi,
    b.hr AS home_runs,
    b.h AS hits,
    b.g AS games
FROM baseball.mlb_historical.batting b
JOIN baseball.mlb_historical.people p ON b.player_id = p.player_id
WHERE b.rbi IS NOT NULL
ORDER BY b.rbi DESC
LIMIT 25
```

### 7. Best Plate Discipline - K/BB Ratio
**Description**: Players with best strikeout-to-walk ratios (min 3000 AB). Shows disciplined hitters.
**Tags**: folder-mlb, mlb, plate-discipline, walks, strikeouts
**Best Chart**: Bar chart

```sql
-- Best Plate Discipline: Career K/BB Ratio
-- Lower is better (fewer strikeouts per walk)
SELECT
    p.name_first || ' ' || p.name_last AS player_name,
    SUM(b.bb) AS career_walks,
    SUM(b.so) AS career_strikeouts,
    ROUND(SUM(b.so) * 1.0 / NULLIF(SUM(b.bb), 0), 2) AS k_bb_ratio,
    SUM(b.ab) AS career_abs,
    COUNT(DISTINCT b.year_id) AS seasons
FROM baseball.mlb_historical.batting b
JOIN baseball.mlb_historical.people p ON b.player_id = p.player_id
GROUP BY b.player_id, p.name_first, p.name_last
HAVING SUM(b.ab) >= 3000 AND SUM(b.bb) > 0
ORDER BY k_bb_ratio ASC
LIMIT 25
```

### 8. Top 15 Career Hits Leaders
**Description**: All-time career hits leaders. The most consistent hitters in MLB history.
**Tags**: folder-mlb, mlb, hits, career-stats, legends
**Best Chart**: Bar chart

```sql
-- Top 15 Career Hits Leaders
-- The most prolific hitters in baseball history
SELECT
    p.name_first || ' ' || p.name_last AS player_name,
    SUM(b.h) AS career_hits,
    SUM(b.ab) AS career_abs,
    ROUND(SUM(b.h) * 1.0 / NULLIF(SUM(b.ab), 0), 3) AS career_avg,
    COUNT(DISTINCT b.year_id) AS seasons_played,
    MIN(b.year_id) AS first_season,
    MAX(b.year_id) AS last_season
FROM baseball.mlb_historical.batting b
JOIN baseball.mlb_historical.people p ON b.player_id = p.player_id
GROUP BY b.player_id, p.name_first, p.name_last
HAVING SUM(b.h) > 0
ORDER BY career_hits DESC
LIMIT 15
```

## Data Model

### Database Structure
- **Database**: `baseball`
- **Schema**: `mlb_historical`

### Key Tables

#### batting table
Key columns:
- `player_id` (string) - Player identifier
- `year_id` (int64) - Season year
- `team_id` (string) - Team code
- `g` (int64) - Games played
- `ab` (int64) - At-bats
- `h` (int64) - Hits
- `hr` (int64) - Home runs
- `r` (int64) - Runs scored
- `rbi` (int64) - Runs batted in
- `sb` (int64) - Stolen bases
- `so` (int64) - Strikeouts
- `bb` (int64) - Walks

#### people table
Key columns:
- `player_id` (string) - Player identifier (primary key)
- `name_first` (string) - First name
- `name_last` (string) - Last name
- `birth_year` (int64) - Birth year
- `debut` (date) - MLB debut date
- `final_game` (date) - Last game date

## Issues Encountered and Resolved

### 1. Incorrect Schema Name
**Problem**: Initially used `baseball.imported` schema, but actual schema is `baseball.mlb_historical`.
**Solution**: Updated all 8 gists to use correct schema name.
**Version**: v2

### 2. Incorrect Column Names
**Problem**: Used generic column names (`first_name`, `last_name`, `home_runs`, `at_bats`) instead of actual Lahman database columns.
**Solution**: Updated to correct column names (`name_first`, `name_last`, `hr`, `ab`).
**Version**: v3

### 3. Player Name Grouping Issue
**Problem**: Grouping by name only combined players with same names (e.g., Ken Griffey Sr. and Jr.).
**Solution**: Added `player_id` to GROUP BY clause for career stat queries.
**Version**: v4 (for affected gists)

## Testing

Tested "Top 10 All-Time Home Run Leaders" query successfully:

| Player | Career HRs | Seasons | First | Last |
|--------|------------|---------|-------|------|
| Barry Bonds | 762 | 22 | 1986 | 2007 |
| Hank Aaron | 755 | 23 | 1954 | 1976 |
| Babe Ruth | 714 | 22 | 1914 | 1935 |
| Albert Pujols | 703 | 22 | 2001 | 2022 |
| Alex Rodriguez | 696 | 22 | 1994 | 2016 |
| Willie Mays | 660 | 23 | 1948 | 1973 |
| Ken Griffey | 630 | 22 | 1989 | 2010 |
| Jim Thome | 612 | 22 | 1991 | 2012 |
| Sammy Sosa | 609 | 18 | 1989 | 2007 |
| Frank Robinson | 586 | 21 | 1956 | 1976 |

## Folder Organization

All gists are organized in the **MLB** folder using the `folder-mlb` tag. This allows users to:
- Filter gists by folder in the UI
- Group related MLB queries together
- Maintain organized gist collections

## Usage in BI Module

These gists are designed to be used directly in the Catalyst BI module for creating dashboards and visualizations:

1. Navigate to BI → Insights
2. Create a new chart
3. Select "From Gist" as data source
4. Choose one of the MLB folder gists
5. Configure chart type and styling
6. Add to dashboard

## Notes

- All gists are set to **public** visibility
- Gist versions track the evolution of fixes (v1-v4)
- Each gist includes SQL comments explaining the query purpose
- Tags facilitate discovery and filtering
- Queries use proper SQL best practices (NULLIF, proper joins, aggregations)
