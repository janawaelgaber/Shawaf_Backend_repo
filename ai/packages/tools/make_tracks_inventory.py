"""Write or check ai/packages/tracks.artifacts.json, the SHA-256 list of vendor/detection and
vendor/tracking (SCRUM-140). ai/packages/tracks.py checks that list before every index call.

    python -m ai.packages.tools.make_tracks_inventory           # rewrite the list from the files on disk
    python -m ai.packages.tools.make_tracks_inventory --check   # compare only, change nothing; exit 1 on any difference

Run the write mode only after the AI team hands over new detection or tracking files, with both
weights installed (python -m ai.packages.tools.download_weights). It refuses to write a list whose weights
are missing or differ from weights.lock.json. __pycache__ and *.pyc are never listed.
"""

import argparse
import hashlib
import json
import sys
from pathlib import Path

AI_DIR = Path(__file__).resolve().parents[2]
VENDOR = AI_DIR / "packages" / "vendor"
INVENTORY = AI_DIR / "packages" / "tracks.artifacts.json"
LOCK = Path(__file__).with_name("weights.lock.json")
PREFIX = "ai/packages/vendor/"
GROUPS = ("detection", "tracking")
WEIGHT_SUFFIXES = (".pt", ".pth", ".safetensors")
NOTE = (
    "SCRUM-140. SHA-256 of every file of vendor/detection and vendor/tracking, code and weights. "
    "ai/packages/tracks.py checks this list before the index package runs; any difference fails the "
    "index call with PIPELINE_UNAVAILABLE. The two weights must equal ai/packages/tools/weights.lock.json. "
    "Regenerate only when the AI team hands over new detection or tracking files."
)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return "sha256:" + digest.hexdigest()


def build(vendor: Path = VENDOR) -> dict[str, str]:
    """Every file under vendor/detection and vendor/tracking, by repository path, with its hash."""
    files = {}
    for group in GROUPS:
        for path in sorted((vendor / group).rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc":
                files[PREFIX + path.relative_to(vendor).as_posix()] = sha256(path)
    return dict(sorted(files.items()))


def locked_weights(lock: Path = LOCK) -> dict[str, str]:
    data = json.loads(lock.read_text(encoding="utf-8"))
    return {item["path"]: item["sha256"] for item in data["files"] if item["group"] in GROUPS}


def differences(listed: dict[str, str], found: dict[str, str]) -> list[str]:
    problems = []
    for name in sorted(set(listed) | set(found)):
        if name not in found:
            problems.append(f"missing on disk: {name}")
        elif name not in listed:
            problems.append(f"not in the list: {name}")
        elif listed[name] != found[name]:
            problems.append(f"hash differs: {name}")
    return problems


def render(files: dict[str, str]) -> str:
    return json.dumps({"note": NOTE, "files": files}, indent=2) + "\n"


def main(argv=None, vendor: Path = VENDOR, inventory: Path = INVENTORY, lock: Path = LOCK) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="compare only; exit 1 on any difference")
    args = parser.parse_args(argv)
    found = build(vendor)
    if args.check:
        try:
            listed = json.loads(inventory.read_text(encoding="utf-8"))["files"]
        except (OSError, ValueError, KeyError) as exc:
            print(f"cannot read {inventory.name}: {exc}", file=sys.stderr)
            return 1
        problems = differences(listed, found)
        for problem in problems:
            print(problem, file=sys.stderr)
        if not problems:
            print(f"OK: {len(found)} files match {inventory.name}")
        return 1 if problems else 0
    weights = {name: digest for name, digest in found.items() if name.endswith(WEIGHT_SUFFIXES)}
    expected = locked_weights(lock)
    if weights != expected:
        for problem in differences(expected, weights):
            print(f"weights.lock.json: {problem}", file=sys.stderr)
        print("Install the weights first (python -m ai.packages.tools.download_weights). Nothing written.", file=sys.stderr)
        return 1
    inventory.write_text(render(found), encoding="utf-8", newline="\n")
    print(f"Wrote {len(found)} files to {inventory.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
