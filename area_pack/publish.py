"""Publishing area packs to an S3-style bucket (Cloudflare R2).

Plain English: the packs live in one public bucket, a folder per country
(gb/solent-<version>.sfarea.gz), with the list of areas, areas.json, at the
top. A file's version is in its name, so a published pack never changes.
The publishing job (.github/workflows/area-packs.yml):

  1. uploads the packs built this time (new names, so nothing a phone is
     downloading is touched; a pack that came out with the version already
     published is not uploaded again, see describe);
  2. writes the new areas.json, keeping every area that wasn't built this
     time from the live list (keep_live), and uploads it last, so the list
     never names a file that isn't there yet;
  3. deletes old pack files no list names any more, once they are a week
     old (stale_objects), so a phone that read the old list a moment ago
     can still finish its download.

The bucket's file list comes from `aws s3 ls s3://BUCKET --recursive`:

  2026-12-12 10:00:00     123456 gb/solent-abc.sfarea.gz

Usage:
  python3 publish.py stale --list areas.json --objects objects.txt [--days 7]
      prints the files to delete, one per line
"""

import argparse
import datetime
import gzip
import hashlib
import json
import struct
import zlib

PACK_SUFFIX = ".sfarea.gz"
LIST_NAME = "areas.json"


def parse_objects(text):
    """{name: (last modified, bytes)} from `aws s3 ls --recursive`."""
    objects = {}
    for line in text.splitlines():
        parts = line.split(None, 3)
        if len(parts) != 4:
            continue
        day, time, size, name = parts
        try:
            when = datetime.datetime.fromisoformat(f"{day}T{time}")
            objects[name] = (when.replace(tzinfo=datetime.timezone.utc),
                             int(size))
        except ValueError:
            continue
    return objects


def read_objects(path):
    with open(path) as f:
        return parse_objects(f.read())


def keep_live(missing, objects_path, list_path):
    """The live list's entries for the areas not built this time, so a
    failed build never takes an area off phones. Stops with an error,
    rather than publish a list that drops areas, when the live list can't
    be read or names a pack the bucket doesn't hold (on 2026-12-09 an
    unreadable list dropped six areas)."""
    objects = read_objects(objects_path)
    if LIST_NAME not in objects:
        print("::warning::no live list yet; nothing to keep")
        return {}
    try:
        with open(list_path) as f:
            live = json.load(f)
    except (OSError, TypeError, ValueError) as ex:
        raise SystemExit("::error::could not read the live list "
                         f"({ex}), so not publishing: it would drop "
                         f"{', '.join(missing)}")
    kept = {}
    for e in live.get("areas", []):
        if e.get("key") not in missing:
            continue
        if e.get("url") not in objects:
            raise SystemExit(f"::error::{e['key']}: not built this time and "
                             f"its live pack {e.get('url')} is not in the "
                             "bucket, so not publishing")
        kept[e["key"]] = e
        print(f"{e['key']}: not built this time; kept the live "
              f"version {e.get('version')}")
    return kept


def describe(entry, path):
    """The list entry for the published pack at PATH, from ENTRY, that of a
    pack just built with the same version; None if PATH isn't that pack.

    A rebuild from the same data has the same version, so the same file
    name, but other bytes: the build dates inside differ. Uploading it would
    change a file that phones and caches are told never changes, and its
    fingerprint with it. So the published file stays, and the list gives
    that file's size, date and fingerprint."""
    try:
        with open(path, "rb") as f:
            packed = f.read()
        pack = gzip.decompress(packed)
        if pack[:8] != b"SFAREA01":
            return None
        n, = struct.unpack_from("<I", pack, 8)
        manifest = json.loads(pack[12:12 + n])
    except (OSError, EOFError, ValueError, struct.error, zlib.error):
        return None
    if (manifest.get("key"), manifest.get("version")) != \
            (entry["key"], entry["version"]):
        return None
    return {**entry, "built": manifest["built"], "bytes": len(pack),
            "downloadBytes": len(packed),
            "sha256": hashlib.sha256(packed).hexdigest()}


def stale_objects(listing, objects, now, keep_days=7):
    """Pack files in the bucket that the list doesn't name and that are
    older than keep_days. Only pack files: the list and the web pages are
    never deleted."""
    named = {e["url"] for e in listing.get("areas", [])}
    cutoff = now - datetime.timedelta(days=keep_days)
    return sorted(name for name, (when, _) in objects.items()
                  if name.endswith(PACK_SUFFIX) and name not in named
                  and when < cutoff)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    st = sub.add_parser("stale")
    st.add_argument("--list", required=True)
    st.add_argument("--objects", required=True)
    st.add_argument("--days", type=int, default=7)
    a = ap.parse_args()
    with open(a.list) as f:
        listing = json.load(f)
    if not listing.get("areas"):
        # An empty list would make every pack look unused.
        raise SystemExit("::error::the new list is empty; deleting nothing")
    now = datetime.datetime.now(datetime.timezone.utc)
    for name in stale_objects(listing, read_objects(a.objects), now, a.days):
        print(name)


if __name__ == "__main__":
    main()
