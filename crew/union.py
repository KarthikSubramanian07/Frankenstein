"""Publish every function the crew has ever recovered, as one folder every lane can rebuild from.

    python -m crew.union                 # -> crew/exports/union/{recovered/, UNION.json}
    python -m crew.union --allow-unverified   # publish without a referee (UNION.json says so)
    python -m crew.union --allow-shrink       # publish even if a function already in the union is lost

Takes the Checker-accepted `recovered/fn_*.c` from every real run (runs/* and crew/exports/*; bench, smoke and
fixture runs are skipped) plus the published union itself, re-verifies them with the referee, keeps one source per
function (the newest that still matches; the published one only when no run has it, because runs/ is not in git),
and writes UNION.json: count, ids, the run each came from, sha1 of each file, and the total code bytes they cover
against the game's total. That is the honest headline: X of 568 functions, Y% of the game's code bytes.

The new union is built next to the old one and swapped in only when it is complete; any refusal or error leaves
the published folder as it was.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tempfile
from pathlib import Path

from .config import ROOT, Config
from .referee import RefereeError, make_referee

OUT = ROOT / "crew" / "exports" / "union"
SKIP = re.compile(r"^(bench|smoke|fx|r_fx|_)")
HEADER = re.compile(r"^/\*.*?\*/\s*", re.S)


def _is_fixture(run_dir: Path) -> bool:
    try:
        return bool(json.loads((run_dir / "metrics.json").read_text()).get("fixture"))
    except (OSError, ValueError):  # unfinished run: its sources still have to pass the referee
        return False


def _candidates(cfg: Config, game: dict) -> dict[str, list[Path]]:
    """Every accepted source per function, best first: runs newest to oldest, then the published union."""
    found: dict[str, list[tuple[float, Path]]] = {}
    for root in (cfg.runs_dir, ROOT / "crew" / "exports"):
        for rec in root.glob("*/recovered"):
            run = rec.parent
            if SKIP.match(run.name) or run.name == "union" or _is_fixture(run):
                continue
            for c in rec.glob("fn_*.c"):
                if c.stem in game:
                    found.setdefault(c.stem, []).append((c.stat().st_mtime, c))
    out = {fn: [c for _, c in sorted(v, key=lambda t: t[0], reverse=True)] for fn, v in found.items()}
    for c in (OUT / "recovered").glob("fn_*.c"):
        if c.stem in game:
            out.setdefault(c.stem, []).append(c)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m crew.union", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--allow-unverified", action="store_true", help="publish even when no referee is reachable")
    ap.add_argument("--allow-shrink", action="store_true", help="publish even if a published function is lost")
    a = ap.parse_args(argv)
    cfg = Config()
    man = json.loads(cfg.manifest_path.read_text())
    game = {f["id"]: f for f in man["functions"] if f["scope"] == "game"}
    ref = make_referee(cfg.referee_url)
    try:
        kind = ref.kind
    except RefereeError as e:
        if not a.allow_unverified:
            print(f"union: not published, nothing can be re-verified ({e}). Start the referee, or pass "
                  "--allow-unverified.", file=sys.stderr)
            return 1
        ref, kind = None, None
    if kind == "mock":
        print("union: not published, the referee is a mock and its MATCH proves nothing", file=sys.stderr)
        return 1
    published = {}
    if (OUT / "UNION.json").exists():
        published = {r["fn"]: r for r in json.loads((OUT / "UNION.json").read_text())["rows"]}

    rows, rejected, sources = [], [], {}
    for fn, cands in sorted(_candidates(cfg, game).items()):
        failed = None
        for c in cands:
            src = c.read_text()
            if ref is not None:
                status = ref.check(fn, HEADER.sub("", src, count=1)).get("status")
                if status != "MATCH":
                    failed = failed or {"fn": fn, "status": status, "from": str(c.relative_to(ROOT))}
                    continue
            sha = hashlib.sha1(src.encode()).hexdigest()
            origin = str(c.parent.parent.relative_to(ROOT))
            if c.parent.parent == OUT and published.get(fn, {}).get("sha1") == sha:
                origin = published[fn]["from"]  # the run that recovered it, even when that run is not on this machine
            sources[c.name] = src
            rows.append({"fn": fn, "size": game[fn]["size"], "split": game[fn]["split"], "from": origin, "sha1": sha})
            break
        else:
            rejected.append(failed)
    lost = sorted(set(published) - {r["fn"] for r in rows})
    if lost and not a.allow_shrink:
        print(f"union: not published, {len(lost)} of {len(published)} published functions would be lost: "
              f"{', '.join(lost[:10])}{' …' if len(lost) > 10 else ''}. Pass --allow-shrink if that is right.",
              file=sys.stderr)
        return 1
    total_bytes = sum(f["size"] for f in game.values())
    got_bytes = sum(r["size"] for r in rows)
    meta = {"v": 1, "functions": len(rows), "of": len(game), "pct_functions": round(100 * len(rows) / len(game), 1),
            "bytes": got_bytes, "of_bytes": total_bytes, "pct_bytes": round(100 * got_bytes / total_bytes, 2),
            "reverified_by_referee": ref is not None, "rejected_on_reverify": rejected,
            "target_rom_sha1": man["game"].get("rom_sha1"), "rows": rows}
    _publish(sources, meta)
    print(f"union: {len(rows)} of {len(game)} game functions ({meta['pct_functions']}%), "
          f"{got_bytes} of {total_bytes} code bytes ({meta['pct_bytes']}%), re-verified={ref is not None}, "
          f"rejected={len(rejected)}")
    return 0


def _publish(sources: dict[str, str], meta: dict) -> None:
    """Write the whole union beside the published one, then swap the two folders."""
    with tempfile.TemporaryDirectory(dir=OUT.parent, prefix=".union-") as tmp:
        new, old = Path(tmp) / "new", Path(tmp) / "old"
        (new / "recovered").mkdir(parents=True)
        for name, src in sources.items():
            (new / "recovered" / name).write_text(src)
        (new / "UNION.json").write_text(json.dumps(meta, indent=2) + "\n")
        if OUT.exists():
            OUT.rename(old)
        try:
            new.rename(OUT)
        except OSError:
            if old.exists():
                old.rename(OUT)
            raise


if __name__ == "__main__":
    sys.exit(main())
