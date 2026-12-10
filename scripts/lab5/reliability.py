"""Sample real readiness/business HTTP; separate planned faults, never extrapolate a week."""

import argparse
import json
import time
from datetime import datetime, timedelta
from pathlib import Path

import httpx

from scripts.lab5.common import Environment, arguments, now, percentile, save


def summarize(samples):
    times = [s["ms"] for s in samples]
    return {
        "samples": len(samples),
        "successful": sum(s["status"] == 200 for s in samples),
        "availability_percent": 100 * sum(s["status"] == 200 for s in samples) / len(samples)
        if samples
        else None,
        "p50_ms": percentile(times, 0.5),
        "p95_ms": percentile(times, 0.95),
        "server_500_count": sum(s["status"] == 500 for s in samples),
    }


def fault_windows(path, end):
    starts = {}
    windows = []
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            event = json.loads(line)
            if event["phase"] == "start":
                starts[event["case"]] = event["at"]
            elif event["case"] in starts:
                windows.append((starts.pop(event["case"]), event["at"]))
    windows.extend((start, end) for start in starts.values())
    return windows


def overlaps_fault(sample, windows):
    end = datetime.fromisoformat(sample["at"])
    start = end - timedelta(milliseconds=sample["ms"])
    return any(
        start <= datetime.fromisoformat(b) and end >= datetime.fromisoformat(a) for a, b in windows
    )


def run(args):
    env = Environment(args.env_file, args.project)
    output = Path(args.output)
    if args.summarize_only:
        recorded = json.loads((output / "reliability.json").read_text())
        samples = [
            json.loads(line)
            for line in (output / "availability-samples.jsonl").read_text().splitlines()
        ]
        return report(
            env,
            output,
            samples,
            recorded["started_at"],
            recorded["ended_at"],
            recorded["sampling_interval_seconds"],
        )
    env.ready()
    fixture = env.seed(1)
    token = fixture["employees"][0]["token"]
    output.mkdir(parents=True, exist_ok=True)
    start = now()
    started = time.monotonic()
    samples = []
    with httpx.Client(
        base_url=env.url, timeout=5, headers={"Authorization": "Bearer " + token}
    ) as client:
        with (output / "availability-samples.jsonl").open("w", encoding="utf-8") as file:
            while time.monotonic() - started < args.seconds:
                if (output / "stop-observation").exists():
                    break
                tick = time.monotonic()
                for name, path in (
                    ("readiness", "/health/ready"),
                    ("business_read", "/api/expenses"),
                ):
                    begin = time.monotonic()
                    status = 0
                    try:
                        status = client.get(path).status_code
                    except httpx.HTTPError:
                        pass
                    sample = {
                        "at": now(),
                        "probe": name,
                        "status": status,
                        "ms": (time.monotonic() - begin) * 1000,
                    }
                    samples.append(sample)
                    file.write(json.dumps(sample) + "\n")
                    file.flush()
                time.sleep(max(0, args.interval - (time.monotonic() - tick)))
    end = now()
    report(env, output, samples, start, end, args.interval)


def report(env, output, samples, start, end, interval):
    windows = fault_windows(output / "fault-events.jsonl", end)
    result = {
        "environment": "isolated-local-staging",
        "started_at": start,
        "ended_at": end,
        "observed_seconds": (
            datetime.fromisoformat(end) - datetime.fromisoformat(start)
        ).total_seconds(),
        "sampling_interval_seconds": interval,
        "method": (
            "successful HTTP samples / actual samples; not a continuous production uptime SLA"
        ),
        "planned_fault_exclusion": (
            "exclude request intervals overlapping a recorded fault/maintenance interval"
        ),
        "probes": {
            name: {
                "whole_window": summarize([s for s in samples if s["probe"] == name]),
                "outside_planned_faults": summarize(
                    [s for s in samples if s["probe"] == name and not overlaps_fault(s, windows)]
                ),
            }
            for name in ("readiness", "business_read")
        },
    }
    with httpx.Client(
        base_url=f"http://localhost:{env.values['PROMETHEUS_PORT']}", timeout=10
    ) as prom:

        def query(expression):
            response = prom.get("/api/v1/query", params={"query": expression})
            response.raise_for_status()
            return response.json()["data"]["result"]

        result["final_exporters"] = [
            {
                "service": r["metric"].get("service", r["metric"].get("instance")),
                "up": float(r["value"][1]),
            }
            for r in query('up{job="rddh"}')
        ]
        result["final_firing_alerts"] = sorted(
            {r["metric"]["alertname"] for r in query('ALERTS{alertstate="firing"}')}
        )
        result["final_snapshot_at"] = now()
    save(output / "reliability.json", result)
    print(json.dumps(result))


if __name__ == "__main__":
    parser = arguments(argparse.ArgumentParser(description=__doc__))
    parser.add_argument("--seconds", type=float, default=1800)
    parser.add_argument("--interval", type=float, default=2)
    parser.add_argument("--output", default="reports/lab5")
    parser.add_argument("--summarize-only", action="store_true")
    run(parser.parse_args())
