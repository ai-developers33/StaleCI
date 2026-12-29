#!/usr/bin/env python3
"""Check StaleCI V20 in place and optionally regenerate 63 files in isolation."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent


def check_files() -> dict[str, str]:
    inventory = {}
    for line in (ROOT / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        expected, name = line.split("  ", 1)
        path = ROOT / name
        if not path.resolve().is_relative_to(ROOT) or name in inventory:
            raise ValueError(f"Invalid inventory entry {name}")
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError(f"File changed or damaged: {name}")
        inventory[name] = expected
    print(f"Matched {len(inventory):,} file checksums.", flush=True)
    return inventory


def blob_id(raw: bytes) -> str:
    return hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest()


def check_sources() -> None:
    blobs = sorted((ROOT / "oss").glob("*objects/*"))
    if len(blobs) != 3206:
        raise ValueError("Expected 3,206 package files")
    for blob in blobs:
        if blob_id(blob.read_bytes()) != blob.name:
            raise ValueError(f"Source object mismatch: {blob.name}")
    for parent in (ROOT, ROOT / "cloud_runner"):
        folder = parent / "data/quix"
        sources = json.loads((folder / "sources.json").read_text(encoding="utf-8"))
        for item in json.loads((folder / "manifest.json").read_text(encoding="utf-8"))["files"]:
            if blob_id(sources[item["path"]].encode("utf-8")) != item["sha"]:
                raise ValueError(f"QuixBugs source mismatch: {item['path']}")
    print("Verified 3,206 pinned objects and both copies of the QuixBugs inputs.", flush=True)


def targets(files: dict[str, str]) -> list[str]:
    selected = ["analysis/v19_audit_summary.json", "analysis/v19_frozen_protocol.json",
                "analysis/v20_audit_summary.json", "results/cascade_episode_decisions_v9.csv"]
    for version, count in [(19, 37), (20, 22)]:
        folder = f"analysis/v{version}_tables/"
        names = sorted(n for n in files if n.startswith(folder) and n.endswith(".csv"))
        if len(names) != count:
            raise ValueError(f"Expected {count} CSV files in {folder}")
        for name in names:
            with (ROOT / name).open(encoding="utf-8", newline="") as stream:
                if not next(csv.DictReader(stream), None):
                    raise ValueError(f"Empty table: {name}")
        selected.extend(names)
    return selected


def run(root, *args):
    subprocess.run([sys.executable, "-B", *args], cwd=root, check=True)


def rebuild(tmp: Path, files: dict[str, str], outputs: list[str]) -> None:
    mirror = tmp / "rebuild"
    for name in files:
        if name in outputs:
            continue
        dst = mirror / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, dst)
    for name in outputs:
        (mirror / name).parent.mkdir(parents=True, exist_ok=True)
    print("Starting rebuild without the 63 expected outputs.", flush=True)
    run(mirror, "code/v20_rebuild_summaries.py")
    mismatches = [n for n in outputs if not (mirror / n).is_file()
                  or hashlib.sha256((mirror / n).read_bytes()).hexdigest() != files[n]]
    if mismatches:
        raise ValueError(f"Missing or changed outputs: {mismatches}")
    print("All 63 regenerated files match byte for byte.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rebuild", action="store_true", help="Also regenerate and compare 63 outputs")
    args = parser.parse_args()
    if not __debug__ or os.environ.get("PYTHONOPTIMIZE"):
        raise SystemExit("Use Python with assertions enabled.")
    if shutil.which("git") is None:
        raise SystemExit("Please install Git and put it on PATH.")
    files = check_files()
    check_sources()
    outputs = targets(files)
    with tempfile.TemporaryDirectory(prefix="staleci-") as dirname:
        tmp = Path(dirname)
        os.environ.update(
            PYTHONDONTWRITEBYTECODE="1", PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
            OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", MPLBACKEND="Agg",
            MPLCONFIGDIR=str(tmp / "mpl"), GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
            GIT_AUTHOR_NAME="StaleCI", GIT_COMMITTER_NAME="StaleCI",
            GIT_AUTHOR_EMAIL="replay@example.org", GIT_COMMITTER_EMAIL="replay@example.org",
        )
        for script in ["test_v4.py", "test_v5_extensions.py", "test_v20_audit.py"]:
            run(ROOT, f"code/{script}")
        figs = tmp / "figures"
        run(ROOT, "code/generate_v20_figures.py", "--v20-root", str(ROOT), "--out", str(figs))
        if len([p for p in figs.glob("*.pdf") if p.read_bytes().startswith(b"%PDF-")]) != 4:
            raise ValueError("Expected four generated PDF figures")
        if args.rebuild:
            rebuild(tmp, files, outputs)
    if check_files() != files:
        raise ValueError("Checksum inventory changed")
    print("PASS — 92 public tests, 4 figures and all archived file checksums.")


if __name__ == "__main__":
    main()
