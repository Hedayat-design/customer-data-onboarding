"""Download the public dataset, pinned to one commit and checked against known hashes."""
import hashlib
import urllib.request
from pathlib import Path

COMMIT = "48916bf09205756a2948a30ec0275ac2e394288d"
BASE = f"https://raw.githubusercontent.com/dedupeio/dedupe-examples/{COMMIT}/csv_example/"
FILES = {
    "csv_example_messy_input.csv": "eabbd703403541b2301e53209c52b731e8f4e25da372ededf0cf0c167ff84360",
    # Holds the answer key. Only evaluate.py opens it.
    "csv_example_input_with_true_ids.csv": "13cbb7b939c4b201f92b09b6e800ae034f1f783d825dda7095fdaccb2793edaa",
}


def fetch(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for name, expected in FILES.items():
        path = folder / name
        if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == expected:
            print(f"have   {name}")
            continue
        with urllib.request.urlopen(BASE + name, timeout=60) as reply:
            body = reply.read()
        if hashlib.sha256(body).hexdigest() != expected:
            raise SystemExit(f"{name} is not the file this project was built on; refusing to use it")
        path.write_bytes(body)
        print(f"fetched {name}")
