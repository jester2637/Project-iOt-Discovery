#!/usr/bin/env python3
"""Create and verify a throttled SQLite-native backup of the Project iOT database."""
import argparse, json, sqlite3, time
from pathlib import Path

def scalar(c,sql):
    return c.execute(sql).fetchone()[0]

def backup(source: Path, destination: Path, *, pages: int=256, sleep_seconds: float=0.05):
    source=source.resolve(); destination=destination.resolve()
    if source == destination:
        raise ValueError("Source and destination must differ")
    destination.parent.mkdir(parents=True,exist_ok=True)
    if destination.exists():
        raise FileExistsError(destination)
    src=sqlite3.connect(f"file:{source}?mode=ro",uri=True,timeout=30)
    # Pin a consistent WAL read snapshot before starting a potentially long
    # incremental backup. Without this, concurrent producer writes may restart
    # copy progress on every sqlite3_backup_step and cause starvation.
    src.execute("BEGIN")
    src.execute("SELECT count(*) FROM sqlite_master").fetchone()
    dst=sqlite3.connect(destination,timeout=30)
    # Backups contain private device/identity records. Protect immediately.
    destination.chmod(0o600)
    progress_state={"remaining":None,"total":None,"calls":0}
    def progress(status,remaining,total):
        progress_state.update(remaining=remaining,total=total,calls=progress_state["calls"]+1)
        if sleep_seconds:
            time.sleep(sleep_seconds)
    try:
        src.backup(dst,pages=pages,progress=progress,sleep=0.25)
        dst.commit()
        quick=dst.execute("PRAGMA quick_check").fetchone()[0]
        fk=list(dst.execute("PRAGMA foreign_key_check"))
        if quick != "ok":
            raise RuntimeError(f"Backup quick_check failed: {quick}")
        if fk:
            raise RuntimeError(f"Backup foreign_key_check failed: {fk[:3]}")
        tables=("devices","observations","identity_keys","control_audit","observation_daily_summaries")
        counts={t:scalar(dst,f'SELECT COUNT(*) FROM "{t}"') for t in tables}
        # End the pinned read snapshot before viewing live source counts.
        # This changes no source rows; it only releases the WAL reader pin.
        src.execute("ROLLBACK")
        source_counts={t:scalar(src,f'SELECT COUNT(*) FROM "{t}"') for t in tables}
        # Do NOT compare current source counts to the snapshot as an invariant.
        # The live retention loop may DELETE observations while this backup is
        # being verified, and an otherwise valid backup can legitimately contain
        # more rows than its now-smaller source. quick_check, foreign_key_check
        # and a completed SQLite online backup validate the snapshot itself.
        return {"quick_check":quick,"foreign_key_errors":0,"counts":counts,
                "source_counts_after_backup":source_counts,
                "source_count_comparison":"informational; source can grow or shrink during online backup",
                "progress_calls":progress_state["calls"],
                "pages_total":progress_state["total"],
                "destination_bytes":destination.stat().st_size}
    except BaseException:
        # Clean up a partial, unverified backup even for SIGINT/KeyboardInterrupt.
        # Never remove the source; the destination is a newly created path only.
        dst.close(); src.close()
        destination.unlink(missing_ok=True)
        raise
    finally:
        try: dst.close()
        except Exception: pass
        try: src.close()
        except Exception: pass

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("source",type=Path); ap.add_argument("destination",type=Path)
    ap.add_argument("--pages",type=int,default=256)
    ap.add_argument("--sleep",type=float,default=0.05)
    args=ap.parse_args()
    if args.pages < 1 or args.sleep < 0:
        raise SystemExit("pages must be >=1 and sleep must be >=0")
    print(json.dumps(backup(args.source,args.destination,pages=args.pages,sleep_seconds=args.sleep),sort_keys=True))
if __name__=="__main__": main()
