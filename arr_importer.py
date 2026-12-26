#!/usr/bin/env python3
"""Auto-import Sonarr/Radarr downloads that are stuck waiting for manual import.

A file is imported only if the app's own manual import scan maps it to the
expected series/movie and reports no rejections (not an upgrade, sample, etc).
"""
import json
import os
import time
import urllib.parse
import urllib.request

DRY_RUN = os.getenv("DRY_RUN", "true").strip().lower() != "false"
ID_ONLY = os.getenv("ID_ONLY", "false").strip().lower() == "true"
INTERVAL = int(os.getenv("INTERVAL", "120"))

APPS = [
    # name, env prefix, queue id field, scan result field
    ("Sonarr", "SONARR", "seriesId", "series"),
    ("Radarr", "RADARR", "movieId", "movie"),
]

seen = set()  # things already handled, so they are not repeated every round


def log(msg):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), msg, flush=True)


def log_once(msg):
    if msg not in seen:
        seen.add(msg)
        log(msg)


def api(base, key, path, params=None, body=None):
    url = f"{base}/api/v3/{path}"
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"X-Api-Key": key, "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.load(resp)


def is_stuck(item):
    state = item.get("trackedDownloadState")
    warned = item.get("trackedDownloadStatus") == "warning"
    if not (state == "importBlocked" or (state == "importPending" and warned)):
        return False
    if not ID_ONLY:
        return True
    return any(
        " by ID" in text
        for status in item.get("statusMessages") or []
        for text in status.get("messages") or []
    )


def stuck_downloads(base, key, id_field):
    """Return {downloadId: (series/movie id, title)}."""
    found, page = {}, 1
    while True:
        data = api(base, key, "queue", {"page": page, "pageSize": 250})
        for item in data["records"]:
            if item.get("downloadId") and item.get(id_field) and is_stuck(item):
                found[item["downloadId"]] = (item[id_field], item.get("title", "?"))
        if not data["records"] or page * 250 >= data["totalRecords"]:
            return found
        page += 1


def build_file(app, candidate, download_id, media_id, media_field):
    """Return (command entry, None) if safe to import, else (None, reason)."""
    if candidate.get("rejections"):
        return None, "; ".join(r["reason"] for r in candidate["rejections"])
    if (candidate.get(media_field) or {}).get("id") != media_id:
        return None, f"not matched to the expected {media_field}"
    if not candidate.get("quality") or not candidate.get("languages"):
        return None, "quality or language missing"

    entry = {
        "path": candidate["path"],
        "folderName": candidate.get("folderName"),
        "quality": candidate["quality"],
        "languages": candidate["languages"],
        "releaseGroup": candidate.get("releaseGroup"),
        "indexerFlags": candidate.get("indexerFlags", 0),
        "downloadId": download_id,
    }
    if app == "Sonarr":
        episodes = [e["id"] for e in candidate.get("episodes") or []]
        if not episodes:
            return None, "no episode matched"
        entry.update(seriesId=media_id, episodeIds=episodes,
                     releaseType=candidate.get("releaseType", "unknown"))
    else:
        entry["movieId"] = media_id
    return entry, None


def process(app, base, key, id_field, media_field):
    for download_id, (media_id, title) in stuck_downloads(base, key, id_field).items():
        try:
            candidates = api(base, key, "manualimport", {
                "downloadId": download_id,
                id_field: media_id,
                "filterExistingFiles": "true",
            })
            if not candidates:
                log_once(f"{app}: no importable files found for {title}")
                continue

            files = []
            for candidate in candidates:
                entry, reason = build_file(app, candidate, download_id, media_id, media_field)
                if reason:
                    log_once(f"{app}: SKIP {candidate['path']}: {reason}")
                elif (app, download_id, entry["path"]) not in seen:
                    files.append(entry)
            if not files:
                continue

            for f in files:
                log(f"{app}: {'WOULD IMPORT' if DRY_RUN else 'IMPORT'} {f['path']}")
            if not DRY_RUN:
                api(base, key, "command",
                    body={"name": "ManualImport", "files": files, "importMode": "auto"})
            seen.update((app, download_id, f["path"]) for f in files)
        except Exception as exc:  # one bad download must not stop the rest
            log(f"{app}: error on {title}: {exc}")


def main():
    apps = []
    for name, prefix, id_field, media_field in APPS:
        url, key = os.getenv(f"{prefix}_URL"), os.getenv(f"{prefix}_API_KEY")
        if url and key:
            apps.append((name, url.rstrip("/"), key, id_field, media_field))
    if not apps:
        raise SystemExit("Set SONARR_URL/SONARR_API_KEY and/or RADARR_URL/RADARR_API_KEY")

    log(f"Watching {', '.join(a[0] for a in apps)} every {INTERVAL}s "
        f"(DRY_RUN={DRY_RUN}, ID_ONLY={ID_ONLY})")
    while True:
        for app in apps:
            try:
                process(*app)
            except Exception as exc:
                log(f"{app[0]}: {exc}")
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
