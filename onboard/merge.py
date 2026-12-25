"""Build one customer from its records, check it is fit to load, and keep a reason for every choice."""
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from .normalize import local_phone
from .sources import Record

# What the CRM stores. "programs" gathers every value; the rest hold one.
FIELDS = ["name", "operator", "street", "unit", "city", "state", "zip", "phone", "fax", "email", "website", "contact",
          "executive_director", "neighborhood", "programs", "naeyc_id", "accredited_until", "idhs_id"]


@dataclass
class Customer:
    records: list[Record]
    values: dict = field(default_factory=dict)
    origin: dict = field(default_factory=dict)       # field -> record it came from
    conflicts: list = field(default_factory=list)    # {"field", "kept", "others", "why"}
    problems: list = field(default_factory=list)     # {"reason", "detail", "suggestion"}: any one blocks the load
    crm_id: str = ""


def build(records: list[Record], rules: dict) -> Customer:
    c = Customer(sorted(records, key=lambda r: (r.rank, r.key)))
    for f in FIELDS:
        having = [r for r in c.records if r.values.get(f)]
        having = [r for r in having if f in r.fixed] or having
        if f == "programs":
            seen = dict.fromkeys(r.values[k] for r in c.records for k in ("program", "programs") if r.values.get(k))
            if seen:
                c.values[f] = "; ".join(sorted({p for v in seen for p in v.split("; ")}))
            continue
        if not having:
            continue
        pick, why = having[0], "most trusted list"
        if f in ("zip", "phone", "street"):
            same = {"phone": local_phone, "zip": str, "street": lambda s: s}[f]
            key = (lambda r: (r.address.number, r.address.street)) if f == "street" else (lambda r: same(r.values[f]))
            votes = Counter(key(r) for r in having)
            top = votes.most_common()
            best = [r for r in having if votes[key(r)] == top[0][1]]
            tied = len({key(r) for r in best}) > 1
            pick = best[0]
            agreeing = [r for r in best if key(r) == key(pick)]
            if f == "phone":        # same number, but one list kept the area code
                pick = max(agreeing, key=lambda r: len(r.values[f]))
            if f == "street":       # same place, but one list kept the direction and "Ave"
                pick = max(agreeing, key=lambda r: bool(r.address.type) + bool(r.address.direction))
            why = "tie, most trusted list" if tied else f"{top[0][1]} of {len(having)} records"
            others = sorted({r.values[f] for r in having if key(r) != key(pick)})
            if f == "zip" and tied:
                c.problems.append({"reason": "zip codes disagree", "detail": " or ".join(sorted({r.values[f] for r in best})),
                                   "suggestion": ""})
        else:
            if f == "name":         # "Ni?o" lost a letter; use another list's spelling if there is one
                pick = next((r for r in having if "?" not in r.values[f]), pick)
            others = sorted({r.values[f] for r in having if r.values[f].lower() != pick.values[f].lower()})
        c.values[f], c.origin[f] = pick.values[f], pick.key
        if others:
            c.conflicts.append({"field": f, "kept": c.values[f], "others": others, "why": why})
    c.values["state"] = "IL"
    c.crm_id = next((r.values["crm_id"] for r in c.records if r.values.get("crm_id")), "")
    need = rules["required"]
    for f in need["fields"]:
        if not c.values.get(f):
            c.problems.append({"reason": f"{f} missing", "detail": "", "suggestion": ""})
    if not any(c.values.get(f) for f in need["one_of"]):
        c.problems.append({"reason": f"no {' or '.join(need['one_of'])}", "detail": "", "suggestion": ""})
    if need.get("full_phone") and len(c.values.get("phone", "")) == 8:
        c.problems.append({"reason": "phone has no area code", "detail": c.values["phone"], "suggestion": ""})
    return c


class ZipGuide:
    """Suggest a zip from neighbours: the nearest known addresses either side, on the same street, if both agree.

    Only ever a suggestion. A person accepts it in the report.
    """

    def __init__(self, records: list[Record], reach: int = 300):
        self.reach, self.street = reach, defaultdict(list)
        votes = defaultdict(Counter)
        for r in records:
            if r.values.get("zip"):
                votes[r.address.direction, r.address.street.replace(" ", ""), int(r.address.number)][r.values["zip"]] += 1
        for (d, s, n), v in votes.items():
            if len(v) == 1:                          # lists that contradict each other are no guide
                self.street[d, s].append((n, next(iter(v))))

    def suggest(self, address, skip_self: bool = False) -> str:
        if not address.number:
            return ""
        n = int(address.number)
        known = self.street.get((address.direction, address.street.replace(" ", "")), [])
        below = max((k for k in known if k[0] <= n and not (skip_self and k[0] == n)), default=None)
        above = min((k for k in known if k[0] >= n and not (skip_self and k[0] == n)), default=None)
        if below and above and below[1] == above[1] and n - below[0] <= self.reach and above[0] - n <= self.reach:
            return below[1]
        return ""
