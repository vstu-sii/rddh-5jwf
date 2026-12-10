"""Closed-loop UC load and receipt-to-recognized saturation; no invented model usage."""

import argparse
import asyncio
import csv
import hashlib
import json
import struct
import time
import uuid
import zlib
from collections import Counter
from pathlib import Path

import httpx

from scripts.lab5.common import ROOT, Environment, arguments, now, percentile, save
from scripts.release_manifest import fingerprint
from scripts.smoke_prototype import synthetic_pdf


def summarize(rows, seconds):
    times = [r["ms"] for r in rows]
    errors = sum(not r["ok"] for r in rows)
    return {
        "samples": len(rows),
        "errors": errors,
        "error_ratio": errors / len(rows) if rows else 1,
        "p50_ms": percentile(times, 0.5),
        "p95_ms": percentile(times, 0.95),
        "max_ms": max(times) if times else None,
        "throughput_per_second": len(rows) / seconds,
        "status_counts": dict(Counter(str(r["status"]) for r in rows)),
    }


async def request(client, method, path, token, **kwargs):
    return await client.request(
        method, path, headers={"Authorization": "Bearer " + token}, **kwargs
    )


async def prepare(client, fixture):
    for user in fixture["employees"]:
        response = await request(
            client,
            "POST",
            "/api/expenses/no-receipt",
            user["token"],
            json={
                "amount_kopecks": 100,
                "purchased_at": "2035-01-01",
                "employee_comment": "Lab5 fixture",
            },
        )
        response.raise_for_status()
        user["expense_id"] = response.json()["id"]
    response = await request(
        client,
        "POST",
        "/api/registries",
        fixture["accountant"]["token"],
        json={
            "period_start": "2035-01-01",
            "period_end": "2035-01-01",
        },
    )
    response.raise_for_status()
    fixture["registry_id"] = response.json()["id"]


async def interactive(client, fixture, concurrency, seconds, rows):
    started = time.monotonic()
    deadline = started + seconds
    initial = len(rows)

    async def user_loop(index):
        user = fixture["employees"][index]
        sequence = index
        while time.monotonic() < deadline:
            choice = sequence % 10
            if choice < 6:
                profile = "UC-status"
                method, path, expected, token, payload = (
                    "GET",
                    f"/api/expenses/{user['expense_id']}",
                    200,
                    user["token"],
                    None,
                )
            elif choice < 9:
                profile = "UC-no-receipt"
                method, path, expected, token, payload = (
                    "POST",
                    "/api/expenses/no-receipt",
                    201,
                    user["token"],
                    {
                        "amount_kopecks": 100,
                        "purchased_at": "2035-01-01",
                        "employee_comment": "Synthetic load",
                    },
                )
            else:
                profile = "UC-registry-csv"
                method, path, expected, token, payload = (
                    "GET",
                    f"/api/registries/{fixture['registry_id']}/csv",
                    200,
                    fixture["accountant"]["token"],
                    None,
                )
            begin = time.monotonic()
            status = 0
            try:
                response = await request(
                    client, method, path, token, **({"json": payload} if payload else {})
                )
                status = response.status_code
            except httpx.HTTPError:
                pass
            rows.append(
                {
                    "phase": "http",
                    "concurrency": concurrency,
                    "profile": profile,
                    "ms": (time.monotonic() - begin) * 1000,
                    "status": status,
                    "ok": status == expected,
                }
            )
            sequence += 1

    await asyncio.gather(*(user_loop(index) for index in range(concurrency)))
    elapsed = time.monotonic() - started
    stage = rows[initial:]
    summary = summarize(stage, elapsed)
    summary.update(concurrency=concurrency, measured_seconds=elapsed)
    summary["profiles"] = {
        name: summarize([r for r in stage if r["profile"] == name], elapsed)
        for name in sorted({r["profile"] for r in stage})
    }
    summary["within_slo"] = (
        summary["error_ratio"] <= 0.01 and (summary["p95_ms"] or float("inf")) <= 1000
    )
    return summary


async def recognize(client, fixture, concurrency, samples, rows, kind):
    semaphore = asyncio.Semaphore(concurrency)
    started = time.monotonic()
    initial = len(rows)

    async def upload(index):
        async with semaphore:
            token = fixture["employees"][index % len(fixture["employees"])]["token"]
            text = f"Skyeng {uuid.uuid4().hex}\nEnglish course 1200.17\nTotal: 1200.17\n10.12.2026"
            data = synthetic_pdf(text)
            photo = kind == "photo" or (kind == "mix" and index % 2 == 1)
            if photo:
                # Identical pixels, unique synthetic metadata: exercise OCR, not file-hash dedup.
                png = (ROOT / "tests/fixtures/load-receipt.png").read_bytes()
                chunk = b"tEXt" + b"Comment\0" + uuid.uuid4().hex.encode()
                data = (
                    png[:-12]
                    + struct.pack(">I", len(chunk) - 4)
                    + chunk
                    + struct.pack(">I", zlib.crc32(chunk))
                    + png[-12:]
                )
            begin = time.monotonic()
            status = 0
            ok = False
            degraded = None
            try:
                response = await request(
                    client,
                    "POST",
                    "/api/expenses",
                    token,
                    files={
                        "file": (
                            "load.png" if photo else "load.pdf",
                            data,
                            "image/png" if photo else "application/pdf",
                        )
                    },
                )
                status = response.status_code
                if status == 202:
                    expense_id = response.json()["id"]
                    while time.monotonic() - begin < 120:
                        detail = await request(client, "GET", f"/api/expenses/{expense_id}", token)
                        detail.raise_for_status()
                        body = detail.json()
                        if body["status"] == "recognized":
                            ok = True
                            degraded = body["runs"][0]["degraded"]
                            break
                        await asyncio.sleep(0.15)
                else:
                    status = response.status_code
            except (httpx.HTTPError, KeyError, IndexError):
                pass
            rows.append(
                {
                    "phase": "recognition",
                    "concurrency": concurrency,
                    "profile": "UC-upload-photo-to-recognized"
                    if photo
                    else "UC-upload-PDF-to-recognized",
                    "ms": (time.monotonic() - begin) * 1000,
                    "status": status,
                    "ok": ok,
                    "degraded": degraded,
                }
            )

    await asyncio.gather(*(upload(index) for index in range(samples)))
    elapsed = time.monotonic() - started
    stage = rows[initial:]
    summary = summarize(stage, elapsed)
    summary.update(
        concurrency=concurrency,
        measured_seconds=elapsed,
        degraded=sum(r.get("degraded") is True for r in stage),
    )
    summary["profiles"] = {
        name: summarize([r for r in stage if r["profile"] == name], elapsed)
        for name in sorted({r["profile"] for r in stage})
    }
    summary["within_slo"] = (
        summary["error_ratio"] <= 0.01 and (summary["p95_ms"] or float("inf")) <= 8000
    )
    return summary


def capacity(stages):
    failures = [stage for stage in stages if not stage["within_slo"]]
    good = [stage["concurrency"] for stage in stages if stage["within_slo"]]
    return {
        "largest_passing_concurrency": max(good) if good else None,
        "first_failing_concurrency": failures[0]["concurrency"] if failures else None,
        "limit_found": bool(failures),
    }


async def run(args):
    environment = Environment(args.env_file, args.project)
    environment.ready()
    levels = [int(n) for n in args.levels.split(",")]
    recognition_levels = [int(n) for n in args.recognition_levels.split(",")]
    assert all(n > 0 for n in [*levels, *recognition_levels])
    fixture = environment.seed(max(*levels, *recognition_levels))
    start = now()
    source = fingerprint()
    rows = []
    http_stages = []
    recognition_stages = []
    async with httpx.AsyncClient(
        base_url=environment.url,
        timeout=45,
        limits=httpx.Limits(
            max_connections=max(levels) * 2 + 10, max_keepalive_connections=max(levels) * 2 + 10
        ),
    ) as client:
        await prepare(client, fixture)
        for count in levels:
            stage = await interactive(client, fixture, count, args.seconds, rows)
            http_stages.append(stage)
            print(json.dumps({"phase": "http", **stage}), flush=True)
            if not stage["within_slo"]:
                break
        for count in recognition_levels:
            stage = await recognize(
                client, fixture, count, args.recognition_samples, rows, args.receipt_kind
            )
            recognition_stages.append(stage)
            print(json.dumps({"phase": "recognition", **stage}), flush=True)
            if not stage["within_slo"]:
                break
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    with (output / "load-samples.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(
            file, fieldnames=["phase", "concurrency", "profile", "ms", "status", "ok", "degraded"]
        )
        writer.writeheader()
        writer.writerows(rows)
    result = {
        "started_at": start,
        "ended_at": now(),
        "environment": "isolated-local-staging",
        "model": "configured Qwen unavailable; real rules/manual fallback",
        "receipt_kind": args.receipt_kind,
        "runtime_source_sha256": source,
        "photo_fixture_sha256": hashlib.sha256(
            (ROOT / "tests/fixtures/load-receipt.png").read_bytes()
        ).hexdigest(),
        "arrival_model": "closed-loop, zero think time; pre-authenticated synthetic users",
        "http_slo": "p95 <=1000 ms, <=1% unexpected responses",
        "recognition_slo": (
            "upload-to-recognized p95 <=8000 ms, <=1% errors; polling resolution 150ms"
        ),
        "http_stages": http_stages,
        "recognition_stages": recognition_stages,
        "http_capacity": capacity(http_stages),
        "recognition_capacity": capacity(recognition_stages),
        "note": (
            "Capacity applies only to this host, fixture and degraded model mode; "
            "not Qwen inference throughput"
        ),
    }
    save(output / "load.json", result)


if __name__ == "__main__":
    parser = arguments(argparse.ArgumentParser(description=__doc__))
    parser.add_argument("--levels", default="1,4,8,16,32,64")
    parser.add_argument("--seconds", type=float, default=15)
    parser.add_argument("--recognition-levels", default="1,4,8,16,32,64")
    parser.add_argument("--recognition-samples", type=int, default=100)
    parser.add_argument("--receipt-kind", choices=["pdf", "photo", "mix"], default="mix")
    parser.add_argument("--output", default="reports/lab5")
    asyncio.run(run(parser.parse_args()))
