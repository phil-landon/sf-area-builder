"""Build a group of area squares in one Actions job, one after another.

Plain English: the world has about 5,000 squares, far more than one
workflow run can give a job each (GitHub allows 256 jobs in a matrix). So
the plan job (plan.py) shares the squares out into groups and each job
runs this script on its group. For every square it:

  1. gets the tide constants: from the bucket's build/tides/ folder if
     they were worked out before, else works them out from a year of a
     Copernicus Marine model (tide_pack/build_tides.py) and puts them in
     the bucket for next time (they hardly ever change, and 5,000 of them
     are too big to keep in git);
  2. in US squares, gets NOAA's tidal current stations the same way
     (build/currents/); in France, the finer depths near harbours too
     (build/harbours/, made by litto3d.py as the pack is built);
  3. builds the pack (build_area_pack.py), with the buoys, lights and
     places from the bucket's OpenStreetMap extract (build/osm/, made by
     the workflow's osm jobs with osm_extract.py), fetched once for the
     whole group;
  4. on main, uploads the pack to the bucket straight away (its name
     carries its version, so nothing a phone is reading changes; the list,
     areas.json, is only written by the last job, once every group is
     done). A pack whose version is already there is left as it is, so
     phones don't download the same data again.

One square failing doesn't stop the rest: it is reported at the end, the
job fails so it shows up, and the publishing job keeps that square's live
version (publish.keep_live).

Bucket access comes from the environment: R2_BUCKET, AWS_ACCESS_KEY_ID,
AWS_SECRET_ACCESS_KEY and AWS_ENDPOINT_URL (the R2 address), as the
workflow sets them. Without them nothing is read from or put in the
bucket. UPLOAD_PACKS=1 also uploads the packs (main only).

Usage:
  python3 area_pack/build_group.py OUT_DIR --areas n50w002,n50w003
"""

import argparse
import glob
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
sys.path.insert(0, HERE)

import osm_extract  # noqa: E402
import publish  # noqa: E402
from areas import AREAS, currents_source, expand, tide_source  # noqa: E402

TIDES_DIR = os.path.join(ROOT, "tide_pack", "constants")
CURRENTS_DIR = os.path.join(ROOT, "tide_pack", "currents")
CACHE = "build"     # the bucket folder for worked-out tides and stations


def bucket():
    """The bucket name when it can be reached, else None."""
    name = os.environ.get("R2_BUCKET", "").strip()
    if name and os.environ.get("AWS_ACCESS_KEY_ID") and \
            os.environ.get("AWS_ENDPOINT_URL"):
        return name
    return None


def aws(*args, quiet=False):
    """Runs the AWS command line tool; True if it worked."""
    r = subprocess.run(["aws", "s3", *args, "--only-show-errors"],
                       capture_output=True, text=True)
    if r.returncode != 0 and not quiet:
        print(f"::warning::aws s3 {' '.join(args[:2])}: "
              f"{(r.stderr or r.stdout).strip()[:300]}")
    return r.returncode == 0


def fetch_cached(kind, name, path):
    """Copies build/KIND/NAME from the bucket to PATH; True if it was
    there."""
    b = bucket()
    if not b or os.path.exists(path):
        return os.path.exists(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    return aws("cp", f"s3://{b}/{CACHE}/{kind}/{name}", path, quiet=True)


def store_cached(kind, name, path):
    b = bucket()
    if b and os.path.exists(path):
        aws("cp", path, f"s3://{b}/{CACHE}/{kind}/{name}",
            "--cache-control", "no-cache")


def run(cmd, log):
    """Runs a step, its output both shown and kept; True if it worked."""
    with open(log, "a") as f:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True, cwd=ROOT)
        for line in p.stdout:
            sys.stdout.write(line)
            f.write(line)
        return p.wait() == 0


def mtime(path):
    return os.path.getmtime(path) if os.path.exists(path) else None


def tides(key, log):
    if tide_source(key) is None:
        return
    path = os.path.join(TIDES_DIR, f"{key}.sftide")
    fetch_cached("tides", f"{key}.sftide", path)
    before = mtime(path)
    ok = run([sys.executable, "-u", "tide_pack/build_tides.py", path,
              "--area", key, "--if-stale"], log)
    if not ok:
        print(f"::warning::{key}: tide constants could not be worked out; "
              "built without new tides")
    elif mtime(path) != before:
        store_cached("tides", f"{key}.sftide", path)


def currents(key, log):
    if not currents_source(key):
        return
    path = os.path.join(CURRENTS_DIR, f"{key}.json")
    if fetch_cached("currents", f"{key}.json", path):
        return
    if run([sys.executable, "-u", "tide_pack/noaa_currents.py", "fetch", key,
            "--if-missing", "--check"], log):
        store_cached("currents", f"{key}.json", path)
    else:
        print(f"::warning::{key}: NOAA current stations could not be "
              "downloaded; built with the model's streams only")


def fetch_osm(keys):
    """Copies the group's squares from every region's OpenStreetMap
    extract (build/osm/vFORMAT/REGION/KEY.json.gz, and each region's
    _built.json) into osm_extract.CACHE_DIR, in one listing of the
    bucket. True if any region's extract was there."""
    b = bucket()
    if not b:
        return bool(osm_extract.available())
    include = ["--include", "*/_built.json"]
    for key in keys:
        include += ["--include", f"*/{key}.json.gz"]
    ok = aws("cp", f"s3://{b}/{CACHE}/osm/v{osm_extract.FORMAT}/",
             osm_extract.CACHE_DIR, "--recursive", "--exclude", "*",
             *include, quiet=True)
    regions = osm_extract.available()
    if not ok or not regions:
        print("::warning::no OpenStreetMap extract in the bucket yet: "
              "buoys and lights from Overpass, packs without places")
    else:
        print("OpenStreetMap extract:", ", ".join(
            f"{r} ({i['built']})" for r, i in sorted(regions.items())))
    return bool(regions)


def upload_pack(out_dir, key):
    """Uploads the pack just built (named in its areas/KEY.json), or, when
    the bucket already has that version, lists the one there instead."""
    listed = os.path.join(out_dir, "areas", f"{key}.json")
    with open(listed) as f:
        entry = json.load(f)
    path = os.path.join(out_dir, entry["url"])
    there = f"s3://{bucket()}/{entry['url']}"
    before = path + ".published"
    if aws("cp", there, before, quiet=True):
        same = publish.describe(entry, before)
        os.remove(before)
        if same:
            print(f"{key}: nothing new since {same['built']}; kept the "
                  f"published version {entry['version']}")
            with open(listed, "w") as f:
                json.dump(same, f, indent=1)
            return True
    return aws("cp", path, there,
               "--content-type", "application/gzip",
               "--cache-control", "public, max-age=31536000, immutable")


def build_one(out_dir, key, upload):
    log = os.path.join(out_dir, "logs", f"{key}.log")
    os.makedirs(os.path.dirname(log), exist_ok=True)
    started = time.time()
    tides(key, log)
    currents(key, log)
    if not run([sys.executable, "-u", "area_pack/build_area_pack.py",
                out_dir, "--areas", key, "--no-index"], log):
        return False, time.time() - started
    if upload and not upload_pack(out_dir, key):
        # Not listed, so phones never look for a file that isn't there.
        os.remove(os.path.join(out_dir, "areas", f"{key}.json"))
        return False, time.time() - started
    return True, time.time() - started


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out_dir")
    ap.add_argument("--areas", required=True,
                    help="comma-separated squares, packs or batches")
    a = ap.parse_args()
    keys = expand([k.strip() for k in a.areas.split(",") if k.strip()])
    upload = os.environ.get("UPLOAD_PACKS") == "1" and bucket() is not None
    os.makedirs(os.path.join(a.out_dir, "areas"), exist_ok=True)
    fetch_osm(keys)
    failed, report = [], []
    for i, key in enumerate(keys, 1):
        print(f"::group::{key} ({i} of {len(keys)}): {AREAS[key]['name']}")
        try:
            ok, took = build_one(a.out_dir, key, upload)
        except Exception as ex:   # one square never stops the rest
            print(f"::error::{key}: {ex}")
            ok, took = False, 0
        print("::endgroup::")
        if not ok:
            failed.append(key)
            print(f"::error::{key} ({AREAS[key]['name']}) failed")
        report.append(f"{key:9} {'ok    ' if ok else 'FAILED'} "
                      f"{took / 60:4.1f} min  {AREAS[key]['name']}")
        # Free the runner's disk: the Copernicus downloads are big.
        tmp = os.environ.get("RUNNER_TEMP", "/tmp")
        for f in glob.glob(os.path.join(tmp, "tide_*.nc")):
            os.remove(f)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    text = "\n".join(["```", *report, "```"])
    print(text)
    if summary:
        with open(summary, "a") as f:
            f.write(f"### {len(keys) - len(failed)} of {len(keys)} squares "
                    "built\n" + text + "\n")
    if failed:
        raise SystemExit(f"{len(failed)} failed: {', '.join(failed)}")


if __name__ == "__main__":
    main()
