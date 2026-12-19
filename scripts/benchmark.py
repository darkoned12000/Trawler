"""Measure the hot paths before touching the download engine.

Usage: python3 scripts/benchmark.py [--headers 50000] [--parts 200]

Runs offscreen with a throwaway database and prints a small table, so a
change to decoding, grouping, search or the queue can be compared against a
baseline instead of guessed at.
"""
import argparse
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from trawler import codec, config, db, junk, models, nntp  # noqa: E402


def timed(label, function, repeat=1):
    best = None
    result = None
    for _ in range(repeat):
        started = time.perf_counter()
        result = function()
        elapsed = time.perf_counter() - started
        best = elapsed if best is None else min(best, elapsed)
    print(f"{label:38} {best * 1000:9.1f} ms")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--headers", type=int, default=50_000)
    parser.add_argument("--parts", type=int, default=200)
    args = parser.parse_args()

    app = QApplication.instance() or QApplication([])  # noqa: F841
    with tempfile.TemporaryDirectory(prefix="trawler-bench-") as tmp:
        config.DATA_DIR = Path(tmp) / "data"
        config.CONFIG_DIR = Path(tmp) / "config"
        config.CONFIG_FILE = config.CONFIG_DIR / "config.json"
        key = db.server_key("bench.example", 563)
        db.save_groups(key, [("alt.bench", args.headers, "", "y", args.headers, 1)])

        chunk = []
        for article in range(1, args.headers + 1):
            subject = (
                f'[01/10] - "bench.part{article % 50:02d}.rar" yEnc '
                f"({article % args.parts + 1}/{args.parts})"
            )
            chunk.append(nntp.header_record(
                article, subject, "bench@example.com",
                "Mon, 07 Dec 2026 10:00:00 +0000",
                f"<bench{article}@example.com>", "", 750_000, 128,
            ))
            if len(chunk) >= 5000:
                db.save_header_chunk(key, "alt.bench", chunk, article)
                chunk = []
        if chunk:
            db.save_header_chunk(key, "alt.bench", chunk, args.headers)

        rows, _total = timed(
            "load_group_headers (20k window)",
            lambda: db.load_group_headers(key, "alt.bench", 20000),
        )
        headers = [db.header_dict(row, "alt.bench") for row in rows]
        roots = timed("build_post_nodes", lambda: models.build_post_nodes(headers, "alt.bench"))
        timed("filter_post_nodes", lambda: models.filter_post_nodes(roots, "", 0, False))
        rules = [{"kind": "subject", "pattern": "sample", "score": -100}]
        timed("junk scoring over headers", lambda: [junk.is_junk(h, rules) for h in headers])

        data = os.urandom(1_000_000)
        encoded = timed(
            "encode_yenc 1 MB",
            lambda: codec.encode_yenc(
                data, name="x.bin", part=1, total=1, begin=1, end=len(data),
                size=len(data),
            ),
        )
        timed("decode_yenc 1 MB", lambda: codec.decode_yenc(encoded))

        for _ in range(20):
            db.queue_insert(key, "alt.bench", "f.bin", "", "/tmp", 1, 1, 1, 0,
                            [(1, "<a>", 1, 1)])
        timed("queue_items (20 rows)", lambda: db.queue_items(key))


if __name__ == "__main__":
    main()
