"""Write the report people read, and the CSV files behind every number in it."""
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path

from .merge import FIELDS
from .pipeline import Result

SHOW = ["name", "street", "zip", "phone", "operator", "program"]


def _safe(value) -> str:
    """Stop a cell that starts like a formula from running when the file is opened in Excel."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in "=+-@\t\r" else text


def _csv(path: Path, header: list[str], rows, safe: bool = True) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        out = csv.writer(f)
        out.writerow(header)
        out.writerows([_safe(v) if safe else v for v in row] for row in rows)


def write(result: Result, folder: Path, digest: str, existing: dict[str, str]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    plan = result.plan
    _csv(folder / "customers_ready.csv", ["customer_id", "action", *FIELDS],
         [[c["id"], "create", *[c["values"].get(f, "") for f in FIELDS]] for c in plan["create"]], safe=False)
    _csv(folder / "quarantine.csv", ["customer", "reason", "detail", "suggestion", "possible_duplicate_of", "source_rows"],
         [[c.values["name"], p["reason"], p["detail"], p["suggestion"], p.get("other", ""), "; ".join(r.key for r in c.records)]
          for c in result.held for p in c.problems]
         + [[r.values.get("name", ""), "row unusable", r.fatal, "", "", r.key] for r in result.unusable])
    _csv(folder / "changes.csv", ["source_row", "field", "before", "after", "rule"],
         [[c.record, c.field, c.before, c.after, c.rule] for c in result.changes])
    _csv(folder / "merges.csv", ["kept_together", "with", "rule", "evidence"],
         [[k.a, k.b, k.answer.rule, k.answer.detail] for k in result.found.links])
    _csv(folder / "crm_diff.csv", ["customer_id", "action", "field", "before", "after"],
         [[c["id"], "create", f, "", v] for c in plan["create"] for f, v in c["values"].items()]
         + [[c["id"], "update", f, a, b] for c in plan["update"] for f, (a, b) in c["changes"].items()]
         + [[k["id"], "kept the CRM's value", k["field"], k["crm"], k["file"]] for k in plan["kept_edits"]])
    data = json.dumps(view(result, digest, existing), ensure_ascii=False).replace("<", "\\u003c")
    template = (Path(__file__).parent / "report.html").read_text(encoding="utf-8")
    (folder / "report.html").write_text(template.replace("/*DATA*/null", data), encoding="utf-8")


def summary(result: Result) -> dict:
    plan = result.plan
    count = lambda kinds: sum(len(c["records"]) for k in kinds for c in plan[k])
    ready = result.ready
    return {
        "rows": len(result.records), "customers": len(ready) + len(result.held),
        "create": len(plan["create"]), "update": len(plan["update"]), "unchanged": len(plan["unchanged"]),
        "kept_edits": len(plan["kept_edits"]), "held": len(result.held), "unusable": len(result.unusable),
        "rows_ready": count(("create", "update", "unchanged")),
        "rows_held": sum(r.source != "CRM" for c in result.held for r in c.records),
        "questions": len(result.found.questions), "changed_cells": sum(c.rule != "spaces tidied" for c in result.changes),
        "phones": sum(bool(c.values.get("phone")) for c in ready),
        "phones_without_area_code": sum(len(c.values.get("phone", "")) == 8 for c in ready),
    }


def view(result: Result, digest: str, existing: dict[str, str]) -> dict:
    row = lambda r: {"key": r.key, "source": r.source} | {f: r.values.get(f, "") for f in SHOW}
    home = {r.key: g for g in result.found.groups for r in g}
    why = defaultdict(list)
    for k in result.found.links:
        why[home[k.a][0].key].append(k.answer.rule)
    rules = defaultdict(lambda: [0, []])
    for c in result.changes:
        rule = c.rule
        if rule.startswith("phone had extra digits"):
            rule = "phone had extra digits after the number"
        slot = rules[c.field if rule.startswith("column moved") else "", rule]
        slot[0] += 1
        if len(slot[1]) < 3 and (c.before, c.after) not in [(e["before"], e["after"]) for e in slot[1]]:
            slot[1].append({"row": c.record, "before": c.before, "after": c.after})
    fixes = []
    for c in result.held:
        blocks = [p for p in c.problems if p["reason"] != "possible duplicate"]
        if blocks:
            fixes.append({"name": c.values["name"], "problems": blocks, "rows": [row(r) for r in c.records],
                          "also": any(p["reason"] == "possible duplicate" for p in c.problems)})
    return {
        "digest": digest, "summary": summary(result), "existing": existing,
        "reasons": Counter(p for c in result.held for p in {q["reason"] for q in c.problems}).most_common(),
        "questions": [{"a": q.a, "b": q.b, "rule": q.answer.rule, "evidence": q.answer.detail,
                       "left": [row(r) for r in home[q.a]], "right": [row(r) for r in home[q.b]]} for q in result.found.questions],
        "fixes": fixes,
        "unusable": [{"key": r.key, "name": r.values.get("name", "") or r.raw.get("Site name", ""),
                      "address": r.raw.get("Address", ""), "why": r.fatal} for r in result.unusable],
        "merges": [{"name": c.values["name"], "rows": [row(r) for r in c.records], "conflicts": c.conflicts,
                    "rules": Counter(why[min(c.records, key=lambda r: r.key).key]).most_common()}
                   for c in sorted(result.ready, key=lambda c: -len(c.records)) if len(c.records) > 1],
        "updates": result.plan["update"], "kept_edits": result.plan["kept_edits"],
        "creates": [{"id": c["id"], **{f: c["values"].get(f, "") for f in ("name", "street", "zip", "phone", "email")},
                     "rows": len(c["records"])} for c in result.plan["create"]],
        "rules": sorted(({"field": f, "rule": r, "count": n, "examples": e} for (f, r), (n, e) in rules.items()),
                        key=lambda x: -x["count"]),
    }
