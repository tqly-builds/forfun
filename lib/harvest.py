from __future__ import annotations

import argparse
import json
import os
import time

import httpx

from .ats import ADAPTERS, parse_board_url

INDEX = "https://index.commoncrawl.org"
QUERIES = {
    "myworkdayjobs.com": "*.myworkdayjobs.com",
    "icims.com": "*.icims.com",
    "bamboohr.com": "*.bamboohr.com",
    "recruitee.com": "*.recruitee.com",
    "breezy.hr": "*.breezy.hr",
    "personio.com": "*.jobs.personio.com",
    "personio.de": "*.jobs.personio.de",
    "boards.greenhouse.io": "boards.greenhouse.io/*",
    "job-boards.greenhouse.io": "job-boards.greenhouse.io/*",
    "jobs.lever.co": "jobs.lever.co/*",
    "jobs.ashbyhq.com": "jobs.ashbyhq.com/*",
    "apply.workable.com": "apply.workable.com/*",
    "jobs.smartrecruiters.com": "jobs.smartrecruiters.com/*",
}
SKIP_ATS = {"paylocity"}
UA = "feed-refresh/1.0"


def load_json(path, default):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return default


def save_json(path, data):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, separators=(",", ":"), sort_keys=True)
    os.replace(tmp, path)


def get(client, url, params=None, tries=4, pause=3.0, sleep=time.sleep):
    for i in range(tries):
        try:
            r = client.get(url, params=params)
            if r.status_code == 200:
                return 200, r.text
            if r.status_code == 404:
                return 404, ""
        except httpx.HTTPError:
            pass
        sleep(pause * 2 ** i)
    return None, ""


def tenants_from(lines):
    out = set()
    for line in lines.splitlines():
        try:
            url = json.loads(line)["url"]
        except (ValueError, KeyError, TypeError):
            continue
        p = parse_board_url(url)
        if p and p[1] and p[0] in ADAPTERS and p[0] not in SKIP_ATS:
            out.add(p)
    return out


def harvest(client, tenants_path, state_path, crawls, deadline, pause=1.0, sleep=time.sleep):
    tenants = {k: set(v) for k, v in load_json(tenants_path, {}).items()}
    state = load_json(state_path, {"done": [], "next": {}})
    done, nxt = set(state.get("done", [])), dict(state.get("next", {}))
    before = sum(len(v) for v in tenants.values())
    stats = {"pages": 0, "failed": 0}

    def flush():
        save_json(tenants_path, {k: sorted(v) for k, v in sorted(tenants.items())})
        save_json(state_path, {"done": sorted(done), "next": nxt})

    for crawl in crawls:
        endpoint = f"{INDEX}/{crawl}-index"
        for name, pattern in QUERIES.items():
            key = f"{crawl}|{name}"
            if key in done:
                continue
            if time.monotonic() > deadline:
                flush()
                return {**stats, "added": sum(len(v) for v in tenants.values()) - before, "stopped": "deadline"}
            params = {"url": pattern, "output": "json", "fl": "url"}
            status, text = get(client, endpoint, {**params, "showNumPages": "true"}, sleep=sleep)
            if status == 404:
                done.add(key)
                continue
            if status is None:
                stats["failed"] += 1
                continue
            try:
                pages = int(json.loads(text)["pages"])
            except (ValueError, KeyError, TypeError):
                pages = 1
            page, finished = int(nxt.get(key, 0)), True
            while page < pages:
                if time.monotonic() > deadline:
                    finished = False
                    break
                status, body = get(client, endpoint, {**params, "page": page}, sleep=sleep)
                if status is None:
                    stats["failed"] += 1
                    finished = False
                    break
                for ats_name, slug in tenants_from(body):
                    tenants.setdefault(ats_name, set()).add(slug)
                page += 1
                nxt[key] = page
                stats["pages"] += 1
                if stats["pages"] % 10 == 0:
                    flush()
                sleep(pause)
            if finished:
                done.add(key)
                nxt.pop(key, None)
    flush()
    return {**stats, "added": sum(len(v) for v in tenants.values()) - before, "stopped": "complete"}


def newest_crawls(client, n, sleep=time.sleep):
    status, text = get(client, f"{INDEX}/collinfo.json", sleep=sleep)
    if status != 200:
        raise SystemExit("index unreachable")
    ids = [c["id"] for c in json.loads(text) if str(c.get("id", "")).startswith("CC-MAIN-")]
    return sorted(ids, reverse=True)[:n]


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--tenants", default="lists/cc_tenants.json")
    p.add_argument("--state", default="state/cc.json")
    p.add_argument("--crawls", type=int, default=3)
    p.add_argument("--minutes", type=float, default=300)
    a = p.parse_args(argv)
    with httpx.Client(timeout=90, headers={"User-Agent": UA}) as client:
        crawls = newest_crawls(client, a.crawls)
        result = harvest(client, a.tenants, a.state, crawls, time.monotonic() + a.minutes * 60)
    print(json.dumps({"crawls": crawls, **result}))


if __name__ == "__main__":
    main()
