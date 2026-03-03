#!/usr/bin/env python3
"""
Pull GA4 yearly per-page traffic and landing page channel data into a JSON file
for use with the CrawlGraph viewer's Traffic overlay mode.

Usage:
  python3 ga4.py --property-id 123456789 --credentials service_account.json
  python3 ga4.py --property-id 123456789 --credentials service_account.json -o traffic.json

Environment variable alternative (instead of --credentials):
  export GOOGLE_APPLICATION_CREDENTIALS=/path/to/service_account.json
  python3 ga4.py --property-id 123456789
"""

import argparse
import json
import os
import sys
from datetime import datetime
from urllib.parse import urlparse

from google.analytics.data_v1beta import BetaAnalyticsDataClient
from google.analytics.data_v1beta.types import (
    DateRange,
    Dimension,
    Metric,
    RunReportRequest,
)
from google.oauth2 import service_account

ROW_LIMIT = 100000


def get_client(credentials_path=None):
    """Create a GA4 API client from a service account JSON file."""
    if credentials_path:
        credentials = service_account.Credentials.from_service_account_file(
            credentials_path,
            scopes=["https://www.googleapis.com/auth/analytics.readonly"],
        )
        return BetaAnalyticsDataClient(credentials=credentials)

    # Fall back to GOOGLE_APPLICATION_CREDENTIALS env var
    return BetaAnalyticsDataClient()


def normalize_path(path):
    """Normalize a URL path to match graph.json conventions."""
    path = path.split("?")[0]
    path = path.lower()
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")
    if not path.startswith("/"):
        path = "/" + path
    return path


def run_paged_report(client, request):
    """Run a GA4 report with automatic pagination."""
    all_rows = []
    offset = 0
    while True:
        request.offset = offset
        request.limit = ROW_LIMIT
        response = client.run_report(request)
        dim_headers = [h.name for h in response.dimension_headers]
        met_headers = [h.name for h in response.metric_headers]
        for row in response.rows:
            r = {}
            for i, dv in enumerate(row.dimension_values):
                r[dim_headers[i]] = dv.value
            for i, mv in enumerate(row.metric_values):
                r[met_headers[i]] = mv.value
            all_rows.append(r)
        if len(response.rows) < ROW_LIMIT:
            break
        offset += ROW_LIMIT
    return all_rows


def fetch_page_traffic(client, property_id, start_date):
    """Report A: page traffic by year."""
    print("Fetching page traffic by year...", file=sys.stderr)
    request = RunReportRequest(
        property=f"properties/{property_id}",
        date_ranges=[DateRange(start_date=start_date, end_date="today")],
        dimensions=[
            Dimension(name="pagePath"),
            Dimension(name="year"),
        ],
        metrics=[
            Metric(name="sessions"),
            Metric(name="totalUsers"),
            Metric(name="screenPageViews"),
        ],
    )
    rows = run_paged_report(client, request)
    print(f"  Got {len(rows)} page-traffic rows", file=sys.stderr)
    return rows


def fetch_landing_channels(client, property_id, start_date):
    """Report B: landing pages by channel and year."""
    print("Fetching landing page channels by year...", file=sys.stderr)
    request = RunReportRequest(
        property=f"properties/{property_id}",
        date_ranges=[DateRange(start_date=start_date, end_date="today")],
        dimensions=[
            Dimension(name="landingPage"),
            Dimension(name="sessionDefaultChannelGrouping"),
            Dimension(name="year"),
        ],
        metrics=[
            Metric(name="sessions"),
            Metric(name="totalUsers"),
        ],
    )
    rows = run_paged_report(client, request)
    print(f"  Got {len(rows)} landing-channel rows", file=sys.stderr)
    return rows


def build_traffic_data(property_id, credentials_path=None, start_date="2020-01-01"):
    client = get_client(credentials_path)

    traffic_rows = fetch_page_traffic(client, property_id, start_date)
    landing_rows = fetch_landing_channels(client, property_id, start_date)

    years_set = set()
    channels_set = set()
    pages = {}

    for row in traffic_rows:
        path = normalize_path(row["pagePath"])
        year = row["year"]
        years_set.add(year)
        if path not in pages:
            pages[path] = {"yearly": {}, "landing": {}}
        if year not in pages[path]["yearly"]:
            pages[path]["yearly"][year] = {"sessions": 0, "users": 0, "pageviews": 0}
        pages[path]["yearly"][year]["sessions"] += int(row["sessions"])
        pages[path]["yearly"][year]["users"] += int(row["totalUsers"])
        pages[path]["yearly"][year]["pageviews"] += int(row["screenPageViews"])

    for row in landing_rows:
        raw = row["landingPage"]
        parsed = urlparse(raw)
        path = normalize_path(parsed.path if parsed.scheme else raw)
        year = row["year"]
        channel = row["sessionDefaultChannelGrouping"]
        years_set.add(year)
        channels_set.add(channel)
        if path not in pages:
            pages[path] = {"yearly": {}, "landing": {}}
        if year not in pages[path]["landing"]:
            pages[path]["landing"][year] = {}
        if channel not in pages[path]["landing"][year]:
            pages[path]["landing"][year][channel] = {"sessions": 0, "users": 0}
        pages[path]["landing"][year][channel]["sessions"] += int(row["sessions"])
        pages[path]["landing"][year][channel]["users"] += int(row["totalUsers"])

    return {
        "generated": datetime.now().isoformat(),
        "years": sorted(years_set),
        "channels": sorted(channels_set),
        "pages": pages,
    }


def main():
    parser = argparse.ArgumentParser(
        description="Pull GA4 traffic data for the CrawlGraph viewer."
    )
    parser.add_argument("--property-id", required=True,
                        help="GA4 property ID (numeric)")
    parser.add_argument("--credentials", default=None,
                        help="Path to service account JSON file "
                             "(or set GOOGLE_APPLICATION_CREDENTIALS)")
    parser.add_argument("--start-date", default="2020-01-01",
                        help="Start date for data pull (default: 2020-01-01)")
    parser.add_argument("-o", "--output", default="traffic.json",
                        help="Output file (default: traffic.json)")
    args = parser.parse_args()

    result = build_traffic_data(args.property_id, args.credentials, args.start_date)

    with open(args.output, "w") as f:
        json.dump(result, f)

    print(f"\nWrote {args.output}", file=sys.stderr)
    print(f"  {len(result['pages'])} unique paths", file=sys.stderr)
    print(f"  Years: {result['years']}", file=sys.stderr)
    print(f"  Channels: {result['channels']}", file=sys.stderr)

    totals = []
    for path, data in result["pages"].items():
        total = sum(y.get("sessions", 0) for y in data["yearly"].values())
        totals.append((total, path))
    totals.sort(reverse=True)
    print(f"\n  Top 10 pages by total sessions:", file=sys.stderr)
    for sessions, path in totals[:10]:
        print(f"    {sessions:>8,}  {path[:60]}", file=sys.stderr)


if __name__ == "__main__":
    main()
