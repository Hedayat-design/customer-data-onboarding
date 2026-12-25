"""Score the matcher against the published answer key. The only module that opens it."""
import csv
import hashlib
from collections import defaultdict
from itertools import combinations
from pathlib import Path

from .match import Groups, group


def read_key(path: Path, config: dict) -> dict[str, str]:
    with path.open(encoding="utf-8", newline="") as f:
        return {f"{config['source'][r['Source']]['label']}:{r['Id']}": r["True Id"] for r in csv.DictReader(f)}


def half(true_id: str) -> str:
    """Rules were tuned on 'tune' and reported on 'test'. Split by customer, so no customer is in both."""
    return "tune" if hashlib.sha256(true_id.encode()).digest()[0] % 2 else "test"


def pairs(groups) -> set[tuple[str, str]]:
    return {tuple(sorted(p)) for g in groups for p in combinations(g, 2)}


def score(found: Groups, truth: dict[str, str]) -> dict:
    keys = {r.key for g in found.groups for r in g}
    real = defaultdict(list)
    for k in keys:
        real[truth[k]].append(k)
    true, made = pairs(real.values()), pairs([[r.key for r in g] for g in found.groups])
    home = {r.key: i for i, g in enumerate(found.groups) for r in g}
    asked = {tuple(sorted((home[q.a], home[q.b]))) for q in found.questions}
    missed = true - made
    in_question = {p for p in missed if tuple(sorted((home[p[0]], home[p[1]]))) in asked}
    return {"records": len(keys), "customers in key": len(real), "groups made": len(found.groups),
            "true pairs": len(true), "made pairs": len(made), "right": len(true & made), "wrong": made - true,
            "missed": missed - in_question, "asked": in_question, "questions": len(found.questions),
            "precision": len(true & made) / max(len(made), 1), "recall": len(true & made) / max(len(true), 1),
            "recall with review": (len(true & made) + len(in_question)) / max(len(true), 1)}


def exact_baseline(records) -> Groups:
    """What a spreadsheet's 'remove duplicates' finds: identical name, address and phone, ignoring case."""
    bins = defaultdict(list)
    for r in records:
        bins[tuple(" ".join((r.raw[c] or "").lower().split()) for c in ("Site name", "Address", "Phone"))].append(r)
    return Groups(list(bins.values()), [], [])


def address_baseline(records) -> Groups:
    """Same cleaned house number and street, nothing else. Shows how much of the key is just the address."""
    bins = defaultdict(list)
    for r in records:
        bins[r.address.number, r.address.direction, r.address.street].append(r)
    return Groups(list(bins.values()), [], [])


def evaluate(records, truth, rules, part: str) -> dict[str, dict]:
    usable = [r for r in records if not r.fatal and (part == "all" or half(truth[r.key]) == part)]
    return {"exact match only": score(exact_baseline(usable), truth), "address only": score(address_baseline(usable), truth),
            "this matcher": score(group(usable, rules), truth)}
