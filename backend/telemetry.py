import json
import math
import time
from decimal import Decimal

SOURCES = ("simulated", "dht11", "dht22")
DAY = 86400


def validate(event, now):
    allowed = {"source", "observed_at", "status", "temperature_c", "humidity_pct"}
    if set(event) - allowed:
        raise ValueError("unknown telemetry field")
    source = event.get("source")
    stamp = event.get("observed_at")
    status = event.get("status")
    if source not in SOURCES:
        raise ValueError("invalid source")
    if type(stamp) is not int or not now - DAY <= stamp <= now + 60:
        raise ValueError("invalid observation time")
    if status == "read_error":
        if "temperature_c" in event or "humidity_pct" in event:
            raise ValueError("read_error includes values")
        return dict(event)
    if status != "ok":
        raise ValueError("invalid status")
    result = dict(event)
    for key, low, high in (("temperature_c", -40, 80), ("humidity_pct", 0, 100)):
        value = event.get(key)
        if type(value) not in (int, float) or not low <= value <= high:
            raise ValueError(f"invalid {key}")
        result[key] = Decimal(str(value))
    return result


def evaluate(store, source, now, limits, sample=None):
    for _ in range(5):
        previous = store.state(source) or {}
        version = int(previous.get("version", 0))
        stamp = sample["observed_at"] if sample else now
        if sample and stamp <= previous.get("last_seen", 0):
            return None
        state = {
            "version": version + 1,
            "last_seen": previous.get("last_seen", 0),
            "failures": previous.get("failures", 0),
            "conditions": list(previous.get("conditions", [])),
        }
        conditions = set(state["conditions"])
        if sample:
            state["last_seen"] = stamp
            state["failures"] = 0 if sample["status"] == "ok" else state["failures"] + 1
            conditions.discard("telemetry_missing")
            if sample["status"] == "ok":
                temperature = sample["temperature_c"]
                humidity = sample["humidity_pct"]
                conditions = set()
                if temperature < limits["temp_min"]:
                    conditions.add("low_temperature")
                if temperature > limits["temp_max"]:
                    conditions.add("high_temperature")
                if humidity < limits["humidity_min"]:
                    conditions.add("low_humidity")
                if humidity > limits["humidity_max"]:
                    conditions.add("high_humidity")
            elif state["failures"] >= limits["failure_count"]:
                conditions.add("sensor_read_failure")
        elif state["last_seen"] and now - state["last_seen"] >= limits["stale_seconds"]:
            conditions.add("telemetry_missing")
        state["conditions"] = sorted(conditions)
        prior = set(previous.get("conditions", []))
        alerts = []
        for status, changed in (("opened", conditions - prior), ("cleared", prior - conditions)):
            for condition in sorted(changed):
                alerts.append({
                    "observed_at": stamp,
                    "condition": condition,
                    "status": status,
                    "expires_at": now + 30 * DAY,
                    "sk": f"A#{stamp:010d}#{version + 1:012d}#{condition}#{status}",
                })
        if sample is None and not alerts:
            return None
        reading = None
        if sample:
            reading = {**sample, "sk": f"R#{stamp:010d}", "expires_at": now + 30 * DAY}
        if store.commit(source, version, state, reading, alerts):
            return alerts
    raise RuntimeError("Concurrent updates exceeded retry limit")


def payload(source, stamp, temperature=None, humidity=None):
    event = {"source": source, "observed_at": stamp, "status": "read_error"}
    if temperature is not None and humidity is not None:
        event.update(status="ok", temperature_c=temperature, humidity_pct=humidity)
    return event


def simulated(stamp, index, scenario):
    if scenario == "demo":
        if index in (3, 4):
            return payload("simulated", stamp, 38.0, 56.0)
        if index in (7, 8, 9):
            return payload("simulated", stamp)
        if index in (12, 13):
            return payload("simulated", stamp, 23.0, 88.0)
    return payload("simulated", stamp, round(22 + 2 * math.sin(index / 6), 1),
                   round(57 + 6 * math.cos(index / 8), 1))


def metric(name, source):
    now_ms = int(time.time() * 1000)
    print(json.dumps({
        "_aws": {"Timestamp": now_ms, "CloudWatchMetrics": [{
            "Namespace": "AviaryTelemetry", "Dimensions": [["Source"]],
            "Metrics": [{"Name": name, "Unit": "Count"}],
        }]},
        "Source": source,
        name: 1,
    }))
