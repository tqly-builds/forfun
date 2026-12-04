from __future__ import annotations

import argparse
import asyncio
import glob
import gzip
import json
import os
import time
import zlib
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

import httpx

from .ats import ADAPTERS, BoardGone
from .classify import eligibility_flags

UA = "Mozilla/5.0 (compatible; feed-refresh/1.0)"
LIMITS = {"workday": 3, "paylocity": 1}
PER_HOST = {"workday": 1}
BOARD_MAX_SECONDS = 900
PAUSE = {"workday": 1.5, "paylocity": 1.5}
DEFAULT_LIMIT = 8
GONE_SKIP_AFTER = 3
GONE_RECHECK_EVERY = 8
CARRY_DAYS = 28


def load_boards(lists_dir):
    boards = set()
    for fp in sorted(glob.glob(os.path.join(lists_dir, "*.json"))):
        with open(fp, encoding="utf-8") as f:
            data = json.load(f)
        name = os.path.basename(fp)[:-5]
        if isinstance(data, dict):
            for ats_name, slugs in data.items():
                if ats_name in ADAPTERS:
                    boards.update((ats_name, s) for s in slugs)
        elif name in ADAPTERS:
            for row in data:
                slug = row.get("guid") if isinstance(row, dict) else row
                if slug:
                    boards.add((name, slug))
    return sorted(boards)


def load_prev(path):
    prev = {}
    if not path:
        return prev
    for fp in glob.glob(os.path.join(path, "shard-*.json.gz")):
        try:
            with gzip.open(fp, "rt", encoding="utf-8") as f:
                data = json.load(f)
            made = str(data.get("generated_at") or "")[:10]
            for b in data["boards"]:
                if b.get("ok") and not b.get("at") and made:
                    b["at"] = made
                prev[(b["a"], b["s"])] = b
        except (OSError, ValueError, KeyError):
            continue
    return prev


def gone_entry(ats_name, slug, g, sk=0):
    return {"a": ats_name, "s": slug, "ok": False, "e": "gone", "g": g, **({"sk": sk} if sk else {})}


def host_key(ats_name, slug):
    if ats_name in PER_HOST:
        parts = slug.split("|")
        return f"{ats_name}|{parts[1] if len(parts) > 1 else ''}"
    return None


def shard_of(board, n):
    return zlib.crc32(f"{board[0]}|{board[1]}".encode()) % n


def pack(job):
    scanned, flags, note = False, "", ""
    if job.desc_flags is not None:
        scanned, flags, note = True, job.desc_flags, job.flag_note or ""
    elif job.description is not None:
        found, note = eligibility_flags(job.description)
        scanned, flags = True, ",".join(sorted(found))
    out = {"i": job.job_id, "t": job.title, "u": job.url, "l": job.location, "dp": job.department,
           "p": job.posted_at, "r": int(bool(job.remote)), "c": job.country_code}
    out = {k: v for k, v in out.items() if v not in (None, "", 0) or k in ("i", "t", "u")}
    if scanned:
        out["f"] = flags
        if note:
            out["n"] = note
    return out


async def run(boards, deadline, transport=None, prev=None, sleep=asyncio.sleep, today=None):
    caps = {ats_name: asyncio.Semaphore(n) for ats_name, n in LIMITS.items()}
    prev = prev or {}
    results = []
    today = today or datetime.now(timezone.utc).date().isoformat()
    oldest = (date.fromisoformat(today) - timedelta(days=CARRY_DAYS)).isoformat()

    def failed(ats_name, slug, e):
        p = prev.get((ats_name, slug)) or {}
        if p.get("ok") and p.get("jobs") and str(p.get("at") or "") >= oldest:
            results.append({"a": ats_name, "s": slug, "ok": True, "jobs": p["jobs"], "at": p["at"], "old": 1})
        else:
            results.append({"a": ats_name, "s": slug, "ok": False, "e": e})
    groups = defaultdict(list)
    for b in boards:
        p = prev.get(b) or {}
        g, sk = int(p.get("g", 0)), int(p.get("sk", 0))
        if p.get("e") == "gone" and g >= GONE_SKIP_AFTER and sk + 1 < GONE_RECHECK_EVERY:
            results.append(gone_entry(b[0], b[1], g, sk + 1))
            continue
        groups[host_key(*b) or b[0]].append(b)

    async with httpx.AsyncClient(timeout=45, headers={"User-Agent": UA}, follow_redirects=True,
                                 http2=transport is None, transport=transport) as client:
        async def one(ats_name, slug):
            left = deadline - time.monotonic()
            if left <= 0:
                failed(ats_name, slug, "deadline")
                return
            try:
                jobs = await asyncio.wait_for(ADAPTERS[ats_name].fetch(client, slug), min(left, BOARD_MAX_SECONDS))
                results.append({"a": ats_name, "s": slug, "ok": True, "jobs": [pack(j) for j in jobs], "at": today})
            except BoardGone:
                p = prev.get((ats_name, slug)) or {}
                g = int(p.get("g", 1 if p.get("e") == "gone" else 0)) + 1
                results.append(gone_entry(ats_name, slug, g))
            except asyncio.TimeoutError:
                e = "deadline" if time.monotonic() >= deadline else "TimeoutError: board took too long"
                failed(ats_name, slug, e)
            except Exception as e:
                failed(ats_name, slug, f"{type(e).__name__}: {e}"[:200])

        async def worker(queue):
            while not queue.empty():
                ats_name, slug = queue.get_nowait()
                cap = caps.get(ats_name)
                if cap:
                    async with cap:
                        await one(ats_name, slug)
                else:
                    await one(ats_name, slug)
                if PAUSE.get(ats_name) and time.monotonic() < deadline:
                    await sleep(PAUSE[ats_name])

        tasks = []
        for key, items in groups.items():
            ats_name = items[0][0]
            queue = asyncio.Queue()
            for b in items:
                queue.put_nowait(b)
            n = PER_HOST[ats_name] if key != ats_name else LIMITS.get(ats_name, DEFAULT_LIMIT)
            tasks += [worker(queue) for _ in range(n)]
        await asyncio.gather(*tasks)
    return results


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--lists", default="lists")
    p.add_argument("--out", default="out")
    p.add_argument("--shard", type=int, default=0)
    p.add_argument("--shards", type=int, default=1)
    p.add_argument("--minutes", type=float, default=320)
    p.add_argument("--prev", default="")
    a = p.parse_args(argv)
    boards = [b for b in load_boards(a.lists) if shard_of(b, a.shards) == a.shard]
    results = asyncio.run(run(boards, time.monotonic() + a.minutes * 60, prev=load_prev(a.prev)))
    os.makedirs(a.out, exist_ok=True)
    payload = {"generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(), "shard": a.shard,
               "shards": a.shards, "boards": results}
    with gzip.open(os.path.join(a.out, f"shard-{a.shard}.json.gz"), "wt", encoding="utf-8") as f:
        json.dump(payload, f, separators=(",", ":"), ensure_ascii=False)
    ok = sum(1 for r in results if r["ok"])
    print(json.dumps({"shard": a.shard, "boards": len(results), "ok": ok,
                      "gone": sum(1 for r in results if r.get("e") == "gone"),
                      "skipped": sum(1 for r in results if r.get("sk")),
                      "jobs": sum(len(r.get("jobs", [])) for r in results)}))


if __name__ == "__main__":
    main()
