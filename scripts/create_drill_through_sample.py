#!/usr/bin/env python3
"""Create sample dashboards demonstrating drill-through navigation.

This script creates:
1. A "Baseball Team Analytics" dashboard with drill-through configured charts
2. A "Team Details" dashboard that receives drill navigation

Drill-through types demonstrated:
- Filter: Click a team bar to filter dashboard by team
- Dashboard: Click a pie slice to navigate to team details dashboard
- URL: Click KPI to open external documentation
"""

import json
import sys
from datetime import datetime
from uuid import UUID

import httpx

API_BASE = "http://192.168.1.18:8000"


def create_dashboard(name: str, description: str, global_filters: list = None) -> dict:
    """Create a dashboard."""
    payload = {
        "name": name,
        "description": description,
        "is_public": False,
    }

    resp = httpx.post(f"{API_BASE}/bi/dashboards", json=payload)
    resp.raise_for_status()
    dashboard = resp.json()

    # If global filters needed, update the dashboard
    if global_filters:
        update_payload = {"global_filters": global_filters}
        resp = httpx.put(f"{API_BASE}/bi/dashboards/{dashboard['id']}", json=update_payload)
        resp.raise_for_status()
        dashboard = resp.json()

    return dashboard


def create_chart(
    dashboard_id: str,
    name: str,
    chart_type: str,
    sql: str,
    x_field: str = None,
    y_field: str = None,
    layout: dict = None,
    drill_config: dict = None,
    value_field: str = None,
) -> dict:
    """Create a chart in a dashboard."""
    chart_config = {}
    if x_field:
        chart_config["x_axis"] = {"field": x_field}
    if y_field:
        chart_config["y_axis"] = {"field": y_field}
    if value_field:
        chart_config["value_field"] = value_field
    chart_config["title"] = name

    payload = {
        "name": name,
        "chart_type": chart_type,
        "data_source": {
            "type": "sql",
            "sql": sql,
        },
        "chart_config": chart_config,
        "layout_config": layout or {"x": 0, "y": 0, "w": 6, "h": 4},
        "cache_ttl": 60,
    }

    resp = httpx.post(f"{API_BASE}/bi/dashboards/{dashboard_id}/charts", json=payload)
    resp.raise_for_status()
    chart = resp.json()

    # Update with drill config if provided
    if drill_config:
        update_payload = {"drill_down": drill_config}
        resp = httpx.put(f"{API_BASE}/bi/charts/{chart['id']}", json=update_payload)
        resp.raise_for_status()
        chart = resp.json()

    return chart


def main():
    print("=" * 60)
    print("Creating Sample Drill-Through Dashboards")
    print("=" * 60)

    # Step 1: Create the detail dashboard first (need its ID for drill navigation)
    print("\n1. Creating 'Team Details' dashboard...")
    team_details_dashboard = create_dashboard(
        name="Team Details",
        description="Detailed batting statistics filtered by team. Navigate here by clicking on the Team Analytics pie chart.",
        global_filters=[
            {
                "id": "team_filter",
                "field": "team_id",
                "label": "Team",
                "filter_type": "select",
                "default_value": None,
            }
        ],
    )
    print(f"   Created dashboard: {team_details_dashboard['id']}")

    # Add charts to detail dashboard
    print("   Adding charts to Team Details dashboard...")

    # Player stats table
    create_chart(
        dashboard_id=team_details_dashboard["id"],
        name="Player Batting Statistics",
        chart_type="table",
        sql="""
            SELECT
                p.name_first || ' ' || p.name_last AS player_name,
                b.year_id,
                b.team_id,
                b.g AS games,
                b.ab AS at_bats,
                b.h AS hits,
                b.hr AS home_runs,
                b.rbi,
                ROUND(CAST(b.h AS DOUBLE) / NULLIF(b.ab, 0), 3) AS batting_avg
            FROM baseball.mlb.batting b
            JOIN baseball.mlb.people p ON b.player_id = p.player_id
            WHERE b.year_id >= 2015 AND b.ab > 100
            ORDER BY b.year_id DESC, home_runs DESC
            LIMIT 100
        """,
        layout={"x": 0, "y": 0, "w": 12, "h": 6},
    )

    # Home runs by year for the team
    create_chart(
        dashboard_id=team_details_dashboard["id"],
        name="Team Home Runs by Year",
        chart_type="line",
        sql="""
            SELECT
                year_id,
                team_id,
                SUM(hr) as total_home_runs
            FROM baseball.mlb.batting
            WHERE year_id >= 2000
            GROUP BY year_id, team_id
            ORDER BY year_id
        """,
        x_field="year_id",
        y_field="total_home_runs",
        layout={"x": 0, "y": 6, "w": 6, "h": 4},
    )

    # RBI leaders
    create_chart(
        dashboard_id=team_details_dashboard["id"],
        name="RBI Leaders",
        chart_type="bar",
        sql="""
            SELECT
                p.name_first || ' ' || p.name_last AS player,
                b.team_id,
                SUM(b.rbi) as total_rbi
            FROM baseball.mlb.batting b
            JOIN baseball.mlb.people p ON b.player_id = p.player_id
            WHERE b.year_id >= 2015 AND b.rbi > 0
            GROUP BY player, b.team_id
            ORDER BY total_rbi DESC
            LIMIT 15
        """,
        x_field="player",
        y_field="total_rbi",
        layout={"x": 6, "y": 6, "w": 6, "h": 4},
    )

    print(f"   Team Details dashboard ready!")

    # Step 2: Create the main analytics dashboard
    print("\n2. Creating 'Baseball Team Analytics' dashboard...")
    main_dashboard = create_dashboard(
        name="Baseball Team Analytics (Drill-Through Demo)",
        description="Click on chart elements to explore data using drill-through navigation. This demonstrates drill-through types: Dashboard navigation and URL opening.",
        global_filters=[],  # No global filters - drill-through demo focuses on navigation
    )
    print(f"   Created dashboard: {main_dashboard['id']}")

    # Add charts with drill-through configs
    print("   Adding charts with drill-through configurations...")

    # Chart 1: Home Runs by Team (Bar) - Drill to Dashboard
    print("   - Home Runs by Team (drill type: dashboard)")
    create_chart(
        dashboard_id=main_dashboard["id"],
        name="Home Runs by Team",
        chart_type="bar",
        sql="""
            SELECT
                team_id,
                SUM(hr) as total_home_runs
            FROM baseball.mlb.batting
            WHERE year_id >= 2015
            GROUP BY team_id
            ORDER BY total_home_runs DESC
            LIMIT 20
        """,
        x_field="team_id",
        y_field="total_home_runs",
        layout={"x": 0, "y": 0, "w": 6, "h": 5},
        drill_config={
            "enabled": True,
            "target_type": "dashboard",
            "target_dashboard_id": team_details_dashboard["id"],
            "parameter_mapping": {"team_id": "team_filter"},
        },
    )

    # Chart 2: Batting Stats by League (Pie) - Drill to Dashboard
    print("   - League Batting Distribution (drill type: dashboard)")
    create_chart(
        dashboard_id=main_dashboard["id"],
        name="Batting Distribution by League",
        chart_type="pie",
        sql="""
            SELECT
                lg_id,
                SUM(h) as total_hits
            FROM baseball.mlb.batting
            WHERE year_id >= 2015 AND lg_id IS NOT NULL
            GROUP BY lg_id
        """,
        x_field="lg_id",
        y_field="total_hits",
        layout={"x": 6, "y": 0, "w": 6, "h": 5},
        drill_config={
            "enabled": True,
            "target_type": "dashboard",
            "target_dashboard_id": team_details_dashboard["id"],
            "parameter_mapping": {
                "lg_id": "team_filter",  # Maps clicked dimension to target filter
            },
        },
    )

    # Chart 3: Total Runs KPI - Drill to URL
    print("   - Total Runs KPI (drill type: url)")
    create_chart(
        dashboard_id=main_dashboard["id"],
        name="Total Runs Scored",
        chart_type="kpi",
        sql="""
            SELECT
                SUM(r) as total_runs,
                COUNT(DISTINCT player_id) as total_players
            FROM baseball.mlb.batting
            WHERE year_id >= 2015
        """,
        value_field="total_runs",
        layout={"x": 0, "y": 5, "w": 3, "h": 3},
        drill_config={
            "enabled": True,
            "target_type": "url",
            "url_template": "https://www.baseball-reference.com/search/search.fcgi?search={value}",
            "open_in_new_tab": True,
        },
    )

    # Chart 4: Player Count KPI - No drill (for comparison)
    print("   - Total Players KPI (no drill)")
    create_chart(
        dashboard_id=main_dashboard["id"],
        name="Active Players",
        chart_type="kpi",
        sql="""
            SELECT
                COUNT(DISTINCT player_id) as player_count
            FROM baseball.mlb.batting
            WHERE year_id >= 2015
        """,
        value_field="player_count",
        layout={"x": 3, "y": 5, "w": 3, "h": 3},
    )

    # Chart 5: Yearly Trends (Line) - Drill to URL
    print("   - Yearly HR Trends (drill type: url)")
    create_chart(
        dashboard_id=main_dashboard["id"],
        name="Home Run Trends by Year",
        chart_type="line",
        sql="""
            SELECT
                year_id,
                SUM(hr) as total_home_runs,
                ROUND(AVG(hr), 2) as avg_home_runs
            FROM baseball.mlb.batting
            WHERE year_id >= 2000
            GROUP BY year_id
            ORDER BY year_id
        """,
        x_field="year_id",
        y_field="total_home_runs",
        layout={"x": 6, "y": 5, "w": 6, "h": 5},
        drill_config={
            "enabled": True,
            "target_type": "url",
            "url_template": "https://www.baseball-reference.com/leagues/majors/{value}.shtml",
            "open_in_new_tab": True,
        },
    )

    # Chart 6: Top Players Table - Drill to URL
    print("   - Top HR Hitters table (drill type: url)")
    create_chart(
        dashboard_id=main_dashboard["id"],
        name="Top Home Run Hitters",
        chart_type="table",
        sql="""
            SELECT
                p.name_first || ' ' || p.name_last AS player,
                b.team_id,
                b.year_id,
                b.hr AS home_runs,
                b.rbi,
                ROUND(CAST(b.h AS DOUBLE) / NULLIF(b.ab, 0), 3) AS batting_avg
            FROM baseball.mlb.batting b
            JOIN baseball.mlb.people p ON b.player_id = p.player_id
            WHERE b.year_id >= 2015 AND b.hr > 25
            ORDER BY home_runs DESC
            LIMIT 20
        """,
        layout={"x": 0, "y": 8, "w": 6, "h": 5},
        drill_config={
            "enabled": True,
            "target_type": "url",
            "url_template": "https://www.baseball-reference.com/search/search.fcgi?search={value}",
            "open_in_new_tab": True,
        },
    )

    print("\n" + "=" * 60)
    print("SUCCESS! Sample drill-through dashboards created.")
    print("=" * 60)
    print(f"\nTo access the dashboards:")
    print(f"  1. Go to http://192.168.1.18:3000")
    print(f"  2. Click the 'Insights' tab in the header")
    print(f"  3. Select 'Baseball Team Analytics (Drill-Through Demo)'")
    print(f"\nMain Dashboard ID: {main_dashboard['id']}")
    print(f"Team Details Dashboard ID: {team_details_dashboard['id']}")
    print("\nDrill-Through Features Demonstrated:")
    print("  1. DASHBOARD: Click team bar or pie slice -> navigates to Team Details")
    print("  2. URL: Click KPI, year, or table row -> opens Baseball Reference")
    print("\nTip: Look for the pointer cursor on drill-enabled charts!")

    return {
        "main_dashboard_id": main_dashboard["id"],
        "detail_dashboard_id": team_details_dashboard["id"],
    }


if __name__ == "__main__":
    try:
        result = main()
        print(f"\nDashboard IDs: {json.dumps(result, indent=2)}")
    except httpx.HTTPStatusError as e:
        print(f"HTTP Error: {e.response.status_code} - {e.response.text}")
        sys.exit(1)
    except Exception as e:
        print(f"Error: {e}")
        sys.exit(1)
