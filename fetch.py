#!/usr/bin/env python3
"""Download the latest podcast episodes into a folder Navidrome scans.

Reads feeds from an OPML file, keeps the newest KEEP episodes per show,
tags them (album/artist = show, genre = Podcast) and removes older ones.

Removal safety:
  - only files this script downloaded (listed in its manifest) are ever removed
  - nothing is removed for a show whose feed failed, came back empty, or whose
    newest KEEP episodes are not all on disk yet
  - removed files go to OUT_DIR/.trash (ignored by Navidrome) and are only
    deleted for good after TRASH_DAYS
  - DRY_RUN=1 logs what would be removed without touching anything

Environment:
  OPML        path to the OPML file             (default /config/feeds.opml)
  OUT_DIR     where episodes go                 (default /music/Podcasts)
  KEEP        episodes kept per show            (default 5)
  INTERVAL    seconds between runs, 0 = once    (default 21600 = 6 h)
  TRASH_DAYS  days removed files stay in .trash (default 14)
  DRY_RUN     1 = never remove anything         (default 0)
"""
import json
import os
import re
import shutil
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

import mutagen

OPML = os.environ.get("OPML", "/config/feeds.opml")
OUT_DIR = os.environ.get("OUT_DIR", "/music/Podcasts")
KEEP = int(os.environ.get("KEEP", "5"))
INTERVAL = int(os.environ.get("INTERVAL", "21600"))
TRASH_DAYS = int(os.environ.get("TRASH_DAYS", "14"))
DRY_RUN = os.environ.get("DRY_RUN", "0") == "1"
MANIFEST = os.path.join(OUT_DIR, ".podcast-fetcher.json")
TRASH = os.path.join(OUT_DIR, ".trash")
UA = "podcast-fetcher/1.0"
AUDIO_EXT = {".mp3", ".m4a", ".aac", ".ogg", ".opus"}
TYPE_EXT = {"audio/mpeg": ".mp3", "audio/mp3": ".mp3", "audio/mp4": ".m4a",
            "audio/x-m4a": ".m4a", "audio/aac": ".aac", "audio/ogg": ".ogg",
            "audio/opus": ".opus"}


def log(*a):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


def safe(name, maxlen=120):
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', " ", name)
    name = re.sub(r"\s+", " ", name).strip().strip(".")
    return name[:maxlen].strip() or "untitled"


def get(url, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    return urllib.request.urlopen(req, timeout=timeout)


def read_opml(path):
    root = ET.parse(path).getroot()
    for o in root.iter("outline"):
        url = o.get("xmlUrl")
        if url:
            yield (o.get("title") or o.get("text") or url), url


def parse_feed(url):
    with get(url) as r:
        root = ET.fromstring(r.read())
    channel = root.find("channel")
    show = (channel.findtext("title") or "").strip()
    episodes = []
    for item in channel.findall("item"):
        enc = item.find("enclosure")
        if enc is None or not enc.get("url"):
            continue
        try:
            date = parsedate_to_datetime(item.findtext("pubDate") or "")
        except (TypeError, ValueError):
            continue
        episodes.append({
            # guid identifies an episode even if its title is edited later
            "id": (item.findtext("guid") or "").strip() or enc.get("url"),
            "title": (item.findtext("title") or "untitled").strip(),
            "url": enc.get("url"),
            "type": (enc.get("type") or "").split(";")[0].strip().lower(),
            "date": date,
        })
    episodes.sort(key=lambda e: e["date"], reverse=True)
    return show, episodes


def ext_for(ep):
    ext = os.path.splitext(ep["url"].split("?")[0])[1].lower()
    return ext if ext in AUDIO_EXT else TYPE_EXT.get(ep["type"], ".mp3")


def tag(path, show, ep):
    try:
        f = mutagen.File(path, easy=True)
        if f is None:
            return
        if f.tags is None:
            f.add_tags()
        f["title"] = ep["title"]
        f["album"] = show
        f["artist"] = show
        f["albumartist"] = show
        f["genre"] = "Podcast"
        f["date"] = ep["date"].strftime("%Y-%m-%d")
        f.save()
    except Exception as e:  # tagging is best effort
        log("  tag failed:", os.path.basename(path), e)


def download(url, dest):
    tmp = dest + ".part"
    try:
        with get(url, timeout=300) as r, open(tmp, "wb") as out:
            while chunk := r.read(1 << 20):
                out.write(chunk)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
    return tmp


# ---------- manifest: which files this script owns ----------

def load_manifest():
    try:
        with open(MANIFEST, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def save_manifest(m):
    tmp = MANIFEST + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(m, f, indent=1, ensure_ascii=False)
    os.replace(tmp, MANIFEST)


# ---------- trash ----------

def setup_trash():
    os.makedirs(TRASH, exist_ok=True)
    open(os.path.join(TRASH, ".ndignore"), "a").close()  # Navidrome skips this folder


def to_trash(folder_name, fname):
    src = os.path.join(OUT_DIR, folder_name, fname)
    dst_dir = os.path.join(TRASH, folder_name)
    os.makedirs(dst_dir, exist_ok=True)
    dst = os.path.join(dst_dir, fname)
    shutil.move(src, dst)
    os.utime(dst)  # mtime = time it entered the trash


def purge_trash():
    limit = time.time() - TRASH_DAYS * 86400
    for dirpath, _, files in os.walk(TRASH):
        for f in files:
            p = os.path.join(dirpath, f)
            if f != ".ndignore" and os.path.getmtime(p) < limit:
                log("purging from trash:", os.path.relpath(p, TRASH))
                if not DRY_RUN:
                    os.remove(p)


# ---------- main logic ----------

def sync_show(name, url, manifest):
    show, episodes = parse_feed(url)
    if not episodes:
        log("  feed has no episodes, skipping (nothing removed)")
        return
    show = show or name
    folder_name = safe(show)
    folder = os.path.join(OUT_DIR, folder_name)
    os.makedirs(folder, exist_ok=True)
    owned = manifest.setdefault(folder_name, {})  # episode id -> filename

    newest = episodes[:KEEP]
    for ep in newest:
        fname = owned.get(ep["id"]) or \
            f"{ep['date']:%Y-%m-%d} - {safe(ep['title'])}{ext_for(ep)}"
        dest = os.path.join(folder, fname)
        if os.path.exists(dest):
            owned[ep["id"]] = fname
            continue
        log("  downloading:", fname)
        try:
            tmp = download(ep["url"], dest)
            tag(tmp, show, ep)  # tag before rename so Navidrome never sees untagged files
            os.replace(tmp, dest)
            owned[ep["id"]] = fname
            save_manifest(manifest)
        except Exception as e:
            log("  download failed:", fname, e)

    keep_ids = {ep["id"] for ep in newest}
    if not all(os.path.exists(os.path.join(folder, owned.get(i, "\0"))) for i in keep_ids):
        log("  not all newest episodes are on disk, skipping removal this run")
        return

    for ep_id, fname in list(owned.items()):
        if ep_id in keep_ids:
            continue
        if not os.path.exists(os.path.join(folder, fname)):
            del owned[ep_id]  # already gone (removed by hand)
            continue
        log(("  [dry run] would move to trash: " if DRY_RUN else "  moving to trash: ") + fname)
        if not DRY_RUN:
            to_trash(folder_name, fname)
            del owned[ep_id]
    save_manifest(manifest)


def run_once():
    os.makedirs(OUT_DIR, exist_ok=True)
    setup_trash()
    manifest = load_manifest()
    for name, url in read_opml(OPML):
        log("checking:", name)
        try:
            sync_show(name, url, manifest)
        except Exception as e:
            log("  feed failed, nothing removed:", e)
    save_manifest(manifest)
    purge_trash()


if __name__ == "__main__":
    if DRY_RUN:
        log("DRY_RUN=1: nothing will be removed")
    while True:
        run_once()
        if INTERVAL <= 0:
            sys.exit(0)
        log(f"sleeping {INTERVAL}s")
        time.sleep(INTERVAL)
