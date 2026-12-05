import argparse
import json
import time
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from backend.telemetry import SOURCES, evaluate, simulated, validate

ROOT = Path(__file__).resolve().parent / "dashboard"
LIMITS = dict(temp_min=5, temp_max=35, humidity_min=25, humidity_max=80,
              failure_count=3, stale_seconds=300)


class DemoStore:
    def __init__(self):
        self.states = {}
        self.rows = []

    def state(self, source):
        return self.states.get(source, {})

    def commit(self, source, version, state, reading, alerts):
        self.states[source] = state
        self.rows.extend({**item, "pk": source} for item in alerts + ([reading] if reading else []))
        return True


def demo_data(now):
    store = DemoStore()
    begin = now - 42 * 60
    for index in range(42):
        stamp = begin + index * 60
        if 24 <= index < 31:
            evaluate(store, "simulated", stamp, LIMITS)
        else:
            sample = validate(simulated(stamp, index, "demo"), stamp)
            evaluate(store, "simulated", stamp, LIMITS, sample)
    return store


class AWSReader:
    def __init__(self, table, region, profile):
        import boto3

        session = boto3.Session(profile_name=profile, region_name=region)
        self.table = session.resource("dynamodb").Table(table)

    def query(self, source, start, end):
        from boto3.dynamodb.conditions import Key

        result = self.table.query(KeyConditionExpression=Key("pk").eq(source) &
                                  Key("sk").between(start, end), ScanIndexForward=False)
        rows = result["Items"]
        while "LastEvaluatedKey" in result:
            result = self.table.query(KeyConditionExpression=Key("pk").eq(source) &
                                      Key("sk").between(start, end), ScanIndexForward=False,
                                      ExclusiveStartKey=result["LastEvaluatedKey"])
            rows.extend(result["Items"])
        return rows

    def state(self, source):
        return self.table.get_item(Key={"pk": source, "sk": "STATE"}).get("Item", {})


def snapshot(reader, source, hours, now):
    after = now - hours * 3600
    if isinstance(reader, DemoStore):
        rows = sorted((row for row in reader.rows if row["pk"] == source
                       and row["observed_at"] >= after), key=lambda row: row["sk"], reverse=True)
        readings = [row for row in rows if row["sk"].startswith("R#")]
        alerts = [row for row in rows if row["sk"].startswith("A#")]
    else:
        readings = reader.query(source, f"R#{after:010d}", f"R#{now + 60:010d}")
        alerts = reader.query(source, f"A#{after:010d}", f"A#{now + 60:010d}#~")
    state = reader.state(source)
    return {
        "source": source,
        "demo": isinstance(reader, DemoStore),
        "as_of": now,
        "readings": [{k: row[k] for k in ("observed_at", "status", "temperature_c", "humidity_pct")
                      if k in row} for row in reversed(readings)],
        "alerts": [{k: row[k] for k in ("observed_at", "status", "condition")} for row in alerts],
        "conditions": state.get("conditions", []),
        "last_seen": state.get("last_seen"),
    }


def json_decimal(value):
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    raise TypeError(f"Cannot serialize {type(value)}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--table")
    parser.add_argument("--region")
    parser.add_argument("--profile")
    parser.add_argument("--port", type=int, default=8787)
    args = parser.parse_args()
    reader = AWSReader(args.table, args.region, args.profile) if args.table else demo_data(int(time.time()))
    assets = {"/": ("index.html", "text/html"), "/dashboard.css": ("dashboard.css", "text/css"),
              "/dashboard.js": ("dashboard.js", "text/javascript")}

    class Handler(BaseHTTPRequestHandler):
        def send_bytes(self, content, mime):
            self.send_response(200)
            self.send_header("Content-Type", mime + "; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        def do_GET(self):
            if self.headers.get("Host") not in (f"127.0.0.1:{args.port}", f"localhost:{args.port}"):
                self.send_error(403)
                return
            parsed = urlsplit(self.path)
            if parsed.path in assets:
                filename, mime = assets[parsed.path]
                self.send_bytes((ROOT / filename).read_bytes(), mime)
                return
            if parsed.path != "/api/telemetry":
                self.send_error(404)
                return
            query = parse_qs(parsed.query)
            source = query.get("source", ["simulated"])[0]
            hours = query.get("hours", ["1"])[0]
            if source not in SOURCES or hours not in ("1", "6", "24"):
                self.send_error(400)
                return
            try:
                result = snapshot(reader, source, int(hours), int(time.time()))
            except Exception as error:
                self.log_error("Dashboard data query failed: %s", error)
                self.send_error(502, "Telemetry query failed")
                return
            self.send_bytes(json.dumps(result, default=json_decimal).encode(), "application/json")

    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        print(f"Open http://127.0.0.1:{args.port}/", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
