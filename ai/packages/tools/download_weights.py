"""Install the AI model weights for PACKAGE_MODE=real (SCRUM-140). Weights are never committed.

Every file, its Hugging Face path and its SHA-256 are pinned in weights.lock.json, at one revision
of the private repository SHAWAFF/shawaf-backend. A file is moved into place only after its hash
matches; a wrong hash stops the install.

    python -m ai.packages.tools.download_weights                        # download (needs read access to the repo)
    python -m ai.packages.tools.download_weights --from-local DIR       # copy already-downloaded files, then verify
    python -m ai.packages.tools.download_weights --verify               # check what is installed, change nothing
    python -m ai.packages.tools.download_weights --only events          # one group: events, nlp, detection, tracking

Downloading uses the Hugging Face login already on this machine (HF_TOKEN or `hf auth login`).
This script never logs in, never stores a token and never prints download URLs.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

AI_DIR = Path(__file__).resolve().parents[2]
REPO_ROOT = AI_DIR.parent
LOCK = Path(__file__).with_name("weights.lock.json")
GROUPS = ("events", "nlp", "detection", "tracking")


def sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return "sha256:" + digest.hexdigest()


def load_lock() -> dict:
    lock = json.loads(LOCK.read_text(encoding="utf-8"))
    if not re.fullmatch(r"[0-9a-f]{40}", lock.get("revision", "")):
        raise ValueError("weights.lock.json must pin a full 40-character revision")
    seen = set()
    for item in lock["files"]:
        target = (REPO_ROOT / item["path"]).resolve()
        if (item["group"] not in GROUPS or item["path"] in seen
                or not target.is_relative_to((AI_DIR / "packages" / "vendor").resolve())
                or not re.fullmatch(r"sha256:[0-9a-f]{64}", item["sha256"])):
            raise ValueError(f"Invalid lock entry {item.get('path')}")
        seen.add(item["path"])
    _check_against_vendor_configs(lock)
    return lock


def _check_against_vendor_configs(lock: dict) -> None:
    """The lock must agree with the hashes the AI team's own code checks at load time."""
    pinned = {item["path"]: item["sha256"] for item in lock["files"]}
    vendor = AI_DIR / "packages" / "vendor"
    expected = {}
    events = json.loads((vendor / "events" / "config.json").read_text(encoding="utf-8"))
    for name, digest in events["weights"].items():
        expected[f"ai/packages/vendor/events/{name}"] = digest
    nlp = json.loads((vendor / "nlp" / "config.json").read_text(encoding="utf-8"))
    for shard in nlp["shards"]:
        expected[f"ai/packages/vendor/nlp/{shard['file']}"] = shard["sha256"]
    for meta in (vendor / "tracking" / "reid").glob("*.pth.json"):
        info = json.loads(meta.read_text(encoding="utf-8"))
        expected[str(meta.with_suffix("").relative_to(REPO_ROOT)).replace(os.sep, "/")] = "sha256:" + info["sha256"]
    for path, digest in expected.items():
        if pinned.get(path) != digest:
            raise ValueError(f"weights.lock.json disagrees with the vendor configuration for {path}")
    # detection/ and tracking/config.json pin their weights too. attributes_best.pt is pinned
    # there but deliberately not installed, so only the files the lock lists are compared.
    for group in ("detection", "tracking"):
        config = json.loads((vendor / group / "config.json").read_text(encoding="utf-8"))
        for name, digest in config["weights"].items():
            path = f"ai/packages/vendor/{group}/{name}"
            if path in pinned and pinned[path] != digest:
                raise ValueError(f"weights.lock.json disagrees with vendor/{group}/config.json for {name}")
    for item in lock["files"]:
        if item["path"] not in expected and not any(
            item["path"] == f"ai/packages/vendor/{group}/{name}"
            for group in ("detection", "tracking")
            for name in json.loads((vendor / group / "config.json").read_text(encoding="utf-8"))["weights"]
        ):
            raise ValueError(f"{item['path']} is not pinned by any vendor configuration")


def selected(lock: dict, only: str) -> list[dict]:
    return [item for item in lock["files"] if only in ("all", item["group"])]


def install_file(source: Path, target: Path, expected: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, suffix=".part", delete=False) as handle:
        temp = Path(handle.name)
    try:
        shutil.copyfile(source, temp)
        if sha(temp) != expected:
            raise ValueError(f"Wrong SHA-256 for {target.name}. Installation stopped.")
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)


def pending(items: list[dict]) -> list[dict]:
    return [item for item in items
            if not (REPO_ROOT / item["path"]).is_file() or sha(REPO_ROOT / item["path"]) != item["sha256"]]


def from_local(items: list[dict], root: Path) -> None:
    """Copy each file from a folder that already holds it (any layout), matched by name and hash."""
    for item in items:
        name = Path(item["path"]).name
        candidates = [root / item["path"], root / item["hf_path"], *root.rglob(name)]
        source = next((c for c in candidates if c.is_file() and sha(c) == item["sha256"]), None)
        if source is None:
            raise ValueError(f"No file with the expected SHA-256 for {name} under {root}")
        install_file(source, REPO_ROOT / item["path"], item["sha256"])
        print("Verified", item["path"])


def from_hub(items: list[dict], lock: dict) -> None:
    from huggingface_hub import HfApi, get_token, hf_hub_download

    token = get_token()
    if not token:
        raise PermissionError(f"Provide HF_TOKEN or run 'hf auth login' with read access to {lock['repo']}.")
    info = HfApi(token=token).model_info(repo_id=lock["repo"], revision=lock["revision"])
    if info.id != lock["repo"] or info.private is not True or info.sha != lock["revision"]:
        raise PermissionError("Expected the private SHAWAFF repository at the pinned revision")
    print(f"Downloading {len(items)} files from {lock['repo']} at {lock['revision']}.")
    for item in items:
        target = REPO_ROOT / item["path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        # Download next to the target (no second copy in the Hugging Face cache), then verify.
        with tempfile.TemporaryDirectory(dir=target.parent, suffix=".part") as staging:
            source = hf_hub_download(repo_id=lock["repo"], filename=item["hf_path"],
                                     revision=lock["revision"], token=token, local_dir=staging)
            install_file(Path(source), target, item["sha256"])
        print("Verified", item["path"])


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--only", choices=GROUPS + ("all",), default="all")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--from-local", type=Path, metavar="DIR")
    source.add_argument("--verify", action="store_true")
    args = parser.parse_args(argv)
    try:
        lock = load_lock()
        items = selected(lock, args.only)
        todo = pending(items)
        if args.verify:
            for item in items:
                print("OK     " if item not in todo else "MISSING", item["path"])
            return 1 if todo else 0
        if not todo:
            print(f"All {len(items)} selected weights are already installed and verified.")
            return 0
        if args.from_local:
            from_local(todo, args.from_local.resolve())
        else:
            from_hub(todo, lock)
        left = pending(items)
        if left:
            raise ValueError(f"{len(left)} files still missing or wrong after install")
        print(f"All {len(items)} selected weights installed and verified.")
        return 0
    except (PermissionError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 1
    except Exception as exc:
        # Do not print signed download URLs or HTTP headers.
        code = getattr(getattr(exc, "response", None), "status_code", None)
        if code in (401, 403, 404):
            print(f"Check read access to {lock['repo']} and the local login. HTTP {code}.", file=sys.stderr)
        else:
            print(f"Install failed ({type(exc).__name__}). Check connectivity and disk space, then rerun.",
                  file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
