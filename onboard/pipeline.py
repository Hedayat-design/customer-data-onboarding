"""Messy rows in; a plan, a quarantine and a full account of every row out. Writes nothing to the CRM."""
import csv
import hashlib
import json
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from . import crm, normalize as n
from .match import DIFFERENT, SAME, Groups, group
from .merge import FIELDS, Customer, ZipGuide, build
from .sources import Change, Record, load_config, read

FIXABLE = {"name", "street", "zip", "phone", "email"}


@dataclass
class Result:
    records: list[Record]
    changes: list[Change]
    found: Groups
    held: list[Customer]
    unusable: list[Record]
    plan: dict
    ready: list[Customer] = field(default_factory=list)


def read_decisions(path: Path) -> dict[tuple[str, str], tuple[str, str]]:
    out = {}
    if not path.exists():
        return out
    with path.open(encoding="utf-8-sig", newline="") as f:
        for i, r in enumerate(csv.DictReader(f), start=2):
            verdict, who = r["decision"].strip().lower(), r["decided_by"].strip()
            if verdict not in (SAME, DIFFERENT) or not who:
                raise SystemExit(f"{path.name} line {i}: needs 'same' or 'different', and who decided")
            pair = tuple(sorted((r["record_a"].strip(), r["record_b"].strip())))
            if out.get(pair, (verdict,))[0] != verdict:
                raise SystemExit(f"{path.name} line {i}: {pair[0]} and {pair[1]} are marked both same and different")
            out[pair] = (verdict, who)
    return out


def apply_fixes(path: Path, records: list[Record], changes: list[Change], rules: dict) -> None:
    if not path.exists():
        return
    by_key = {r.key: r for r in records}
    with path.open(encoding="utf-8-sig", newline="") as f:
        for i, r in enumerate(csv.DictReader(f), start=2):
            key, name, value, who = (r[k].strip() for k in ("record", "field", "value", "decided_by"))
            if name not in FIXABLE or not value or not who:
                raise SystemExit(f"{path.name} line {i}: needs a field from {sorted(FIXABLE)}, a value, and who decided")
            rec = by_key.get(key)
            if not rec:
                continue
            old, problem = rec.values.get(name, ""), ""
            if name == "zip":
                value, problem = n.read_zip(value, rules["zip"]["low"], rules["zip"]["high"])
            elif name == "phone":
                value, problem = n.read_phone(value)
                problem = "" if value else problem
            elif name == "street":
                address, notes = n.read_address(value)
                value, problem = address.line, "" if address.line else (notes or ["unreadable"])[0]
                rec.address = address if address.line else rec.address
            if problem:
                raise SystemExit(f"{path.name} line {i}: {problem}")
            rec.values[name] = value
            rec.fixed.add(name)
            changes.append(Change(key, name, old, value, f"fixed by {who}"))
            if rec.fatal.startswith(("no usable street", "no name")) and rec.address.line and rec.values.get("name"):
                rec.fatal = ""


def crm_records(state: dict, present: set[str]) -> list[Record]:
    """CRM customers whose original rows are not in this delivery still have to be checked for duplicates."""
    linked_here = {state["links"][k] for k in present if k in state["links"]}
    out = []
    for cid, values in state["customers"].items():
        if cid in linked_here:
            continue
        address, _ = n.read_address(values["street"])
        if address.line:
            out.append(Record(f"CRM:{cid}", "CRM", 0, {}, dict(values) | {"crm_id": cid}, address))
    return out


def run(source: Path, root: Path, crm_path: Path, only: set[str] | None = None) -> Result:
    config, rules = load_config(root / "config/sources.toml"), load_config(root / "config/rules.toml")
    records, changes = read(source, config, rules, only)
    apply_fixes(root / "decisions/fixes.csv", records, changes, rules)
    state = crm.snapshot(crm_path)
    usable = [r for r in records if not r.fatal]
    pool = usable + crm_records(state, {r.key for r in usable})

    decisions = read_decisions(root / "decisions/matches.csv")
    said_different = [p for p, (v, _) in decisions.items() if v == DIFFERENT]
    first = {}
    for r in usable:                        # rows already loaded as one customer stay one customer
        cid = state["links"].get(r.key)
        if cid:
            if cid in first:
                decisions[tuple(sorted((first[cid], r.key)))] = (SAME, "an earlier load")
            first.setdefault(cid, r.key)
    found = group(pool, rules, decisions)

    guide = ZipGuide(pool)
    customers = [build(g, rules) for g in found.groups]
    home = {r.key: c for c in customers for r in c.records}
    for c in customers:
        ids = {state["links"][r.key] for r in c.records if r.key in state["links"]} | ({c.crm_id} if c.crm_id else set())
        ids |= {r.values["crm_id"] for r in c.records if r.values.get("crm_id")}
        if len(ids) > 1:
            c.problems.append({"reason": "would join customers already separate in the CRM", "detail": ", ".join(sorted(ids)), "suggestion": ""})
        c.crm_id = min(ids) if ids else ""
        for p in c.problems:
            if p["reason"] in ("zip missing", "zip codes disagree"):
                p["suggestion"] = guide.suggest(next(r.address for r in c.records if r.key == c.origin["street"]))
    for q in found.questions:
        for me, other in ((q.a, q.b), (q.b, q.a)):
            home[me].problems.append({"reason": "possible duplicate", "detail": q.answer.rule, "suggestion": "", "me": me,
                                      "other": other, "evidence": q.answer.detail})
    for a, b in said_different:
        if a in home and b in home and home[a] is home[b]:
            home[a].problems.append({"reason": "marked different, but matched as one", "detail": f"{a} and {b}", "suggestion": ""})

    ours = [c for c in customers if any(r.source != "CRM" for r in c.records)]
    ready = [c for c in ours if not c.problems]
    plan = make_plan(ready, state)
    result = Result(records, changes, found, [c for c in ours if c.problems], [r for r in records if r.fatal], plan, ready)
    check_accounts(result)
    return result


def make_plan(ready: list[Customer], state: dict) -> dict:
    plan = {"crm_fingerprint": state["fingerprint"], "create": [], "update": [], "unchanged": [], "kept_edits": []}
    for c in ready:
        rows = [r.key for r in c.records if r.source != "CRM"]
        new_rows = [k for k in rows if k not in state["links"]]
        values = {f: c.values[f] for f in FIELDS if c.values.get(f)}
        if not c.crm_id:
            cid = "C-" + hashlib.sha256(min(rows).encode()).hexdigest()[:10]
            plan["create"].append({"id": cid, "values": values, "records": rows, "new_records": new_rows})
            continue
        now, wrote = state["customers"][c.crm_id], state["loaded"].get(c.crm_id, {})
        changed = {}
        for f, new in values.items():
            old = now.get(f)
            if old == new:
                continue
            if old and wrote.get(f) != old:         # a person typed this in the CRM; it is theirs
                plan["kept_edits"].append({"id": c.crm_id, "name": now["name"], "field": f, "crm": old, "file": new})
            elif not old and wrote.get(f):          # a person cleared it
                plan["kept_edits"].append({"id": c.crm_id, "name": now["name"], "field": f, "crm": "", "file": new})
            else:
                changed[f] = [old, new]
        entry = {"id": c.crm_id, "name": now["name"], "records": rows, "new_records": new_rows}
        plan["update" if changed else "unchanged"].append(entry | ({"changes": changed} if changed else {}))
    return plan


def check_accounts(r: Result) -> None:
    """Every row read must end in exactly one place. Stop rather than lose one quietly."""
    ends = Counter(k for kind in ("create", "update", "unchanged") for c in r.plan[kind] for k in c["records"])
    ends += Counter(x.key for c in r.held for x in c.records if x.source != "CRM") + Counter(x.key for x in r.unusable)
    if ends != Counter(x.key for x in r.records):
        raise SystemExit("Internal error: some rows are missing from the result or counted twice. Nothing was written.")


def plan_bytes(plan: dict) -> bytes:
    return json.dumps(plan, ensure_ascii=False, indent=1, sort_keys=True).encode()
