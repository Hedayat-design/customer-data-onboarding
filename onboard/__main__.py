"""python -m onboard fetch | run | approve | load | undo | evaluate"""
import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import crm, evaluate, fetch, report
from .pipeline import plan_bytes, run
from .sources import load_config, read

ROOT = Path(__file__).resolve().parent.parent
INPUT = "csv_example_messy_input.csv"
KEY = "csv_example_input_with_true_ids.csv"


def main(argv=None) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(prog="onboard")
    p.add_argument("--root", type=Path, default=ROOT, help="folder holding config, decisions, data and out")
    p.add_argument("--crm", type=Path, help="CRM file (default: crm.db in the root)")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("fetch", help="download the public dataset")
    r = sub.add_parser("run", help="clean, match, check, and write the plan and report")
    r.add_argument("--input", type=Path)
    r.add_argument("--lists", help='only these lists, for example "DFSS 2011,Ounce 2011"')
    a = sub.add_parser("approve", help="approve the current plan")
    a.add_argument("--by", required=True, help="your name")
    sub.add_parser("load", help="load the approved plan")
    sub.add_parser("undo", help="take back the last load")
    sub.add_parser("evaluate", help="score the matcher against the published answer key")
    args = p.parse_args(argv)
    root, out = args.root, args.root / "out"
    db = args.crm or root / "crm.db"
    globals()["do_" + args.command](args, root, out, db)


def do_fetch(args, root, out, db):
    fetch.fetch(root / "data")


def do_run(args, root, out, db):
    source = args.input or root / "data" / INPUT
    if not source.exists():
        raise SystemExit(f"{source} not found. Run: python -m onboard fetch")
    only = None
    if args.lists:
        only = {x.strip() for x in args.lists.split(",")}
        known = {s["label"] for s in load_config(root / "config/sources.toml")["source"].values()}
        if only - known:
            raise SystemExit(f"Unknown list {sorted(only - known)}. Known: {sorted(known)}")
    result = run(source, root, db, only)
    body = plan_bytes(result.plan)
    digest = hashlib.sha256(body).hexdigest()
    existing = {n: (root / "decisions" / n).read_text(encoding="utf-8-sig") if (root / "decisions" / n).exists() else head
                for n, head in (("matches.csv", "record_a,record_b,decision,decided_by,note"), ("fixes.csv", "record,field,value,decided_by,note"))}
    report.write(result, out, digest, existing)
    (out / "plan.json").write_bytes(body)
    (out / "approval.json").unlink(missing_ok=True)        # an old approval never covers a new plan
    s = report.summary(result)
    print(f"{s['rows']:,} rows -> {s['customers']:,} customers")
    print(f"  ready     {s['create']:,} new, {s['update']:,} updated, {s['unchanged']:,} unchanged  ({s['rows_ready']:,} rows)")
    print(f"  held      {s['held']:,} customers  ({s['rows_held']:,} rows), {s['questions']} possible duplicates to settle")
    print(f"  unusable  {s['unusable']:,} rows")
    if s["kept_edits"]:
        print(f"  left alone: {s['kept_edits']} values someone edited in the CRM")
    print(f"Report: {out / 'report.html'}\nNothing is loaded yet. Next: python -m onboard approve --by \"Your name\"")


def _plan(out: Path) -> tuple[dict, str]:
    path = out / "plan.json"
    if not path.exists():
        raise SystemExit("No plan yet. Run: python -m onboard run")
    body = path.read_bytes()
    return json.loads(body), hashlib.sha256(body).hexdigest()


def do_approve(args, root, out, db):
    plan, digest = _plan(out)
    if not args.by.strip():
        raise SystemExit("An approval needs a name.")
    note = {"plan": digest, "by": args.by.strip(), "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    (out / "approval.json").write_text(json.dumps(note, indent=1), encoding="utf-8")
    print(f"Approved by {note['by']}: {len(plan['create']):,} new, {len(plan['update']):,} updated. Next: python -m onboard load")


def do_load(args, root, out, db):
    plan, digest = _plan(out)
    path = out / "approval.json"
    note = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if note.get("plan") != digest:
        raise SystemExit("This plan has not been approved, or it changed after approval. Nothing was loaded.")
    done = crm.load(db, plan, digest, note["by"])
    print(f"Loaded: {done['created']:,} created, {done['updated']:,} updated. The CRM now holds {done['customers']:,} customers.")


def do_undo(args, root, out, db):
    done = crm.undo(db)
    print(f"Undone: {done['removed']:,} removed, {done['restored']:,} put back as they were.")


def do_evaluate(args, root, out, db):
    config, rules = load_config(root / "config/sources.toml"), load_config(root / "config/rules.toml")
    records, _ = read(root / "data" / INPUT, config, rules)
    truth = evaluate.read_key(root / "data" / KEY, config)
    print(f"{'':28}{'merged pairs':>14}{'key agrees':>12}{'found':>8}{'found or asked':>16}{'questions':>11}")
    for part in ("tune", "test", "all"):
        for name, s in evaluate.evaluate(records, truth, rules, part).items():
            print(f"{part + ': ' + name:28}{s['made pairs']:>14,}{s['precision']:>12.1%}{s['recall']:>8.1%}{s['recall with review']:>16.1%}{s['questions']:>11}")


if __name__ == "__main__":
    main()
