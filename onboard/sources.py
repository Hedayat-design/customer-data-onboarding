"""Read the combined file, work out each row's real layout, and return clean records plus every change made."""
import csv
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from . import normalize as n

BASE_COLUMNS = {"True Id", "Id", "Source", "Site name", "Address", "Zip", "Phone"}

CHECKS = {
    "yesno": lambda v: v.lower() in ("yes", "no"),
    "email": lambda v: bool(re.fullmatch(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}", v)),
    "url": lambda v: bool(re.fullmatch(r"(?i)(https?:/*)?[\w-]+(\.[\w-]+)+(/\S*)?", v)),
    "date": lambda v: bool(re.fullmatch(r"\d\d?/\d\d?/\d\d(\d\d)?", v)),
    "int": lambda v: v.isdigit(),
    "idhs": lambda v: bool(re.fullmatch(r"\d{4}-\d{4}-\d{4}-\d{3}", v)),
    "phone10": lambda v: len(re.sub(r"\D", "", v)) == 10,
    # Text that is really another type means the row is misaligned.
    "text": lambda v: not (v.isdigit() or v.lower() in ("yes", "no") or "@" in v
                           or re.match(r"(?i)https?:|www\.|\d+/\d+/\d+$", v)),
}


@dataclass
class Record:
    key: str                                   # "<source label>:<row id>", stable between runs
    source: str                                # short label
    rank: int                                  # 1 = most trusted when values disagree
    raw: dict
    values: dict = field(default_factory=dict)
    address: n.Address = field(default_factory=n.Address)
    issues: list = field(default_factory=list)   # things a person may want to know
    fixed: set = field(default_factory=set)      # fields a person corrected; these win every disagreement
    fatal: str = ""                              # reason the row cannot be used at all


@dataclass(frozen=True)
class Change:
    record: str
    field: str
    before: str
    after: str
    rule: str


def load_config(path: Path) -> dict:
    return tomllib.loads(path.read_text(encoding="utf-8"))


def pick_layout(row: dict, layouts: list[dict]) -> tuple[dict | None, str]:
    """First layout whose columns explain every filled cell and whose typed values all look right."""
    filled = {k: v.strip() for k, v in row.items() if k not in BASE_COLUMNS and (v or "").strip()}
    why = ""
    for layout in layouts:
        columns = layout["fields"]
        extra = set(filled) - set(columns.values())
        bad = [f"{f} is '{filled[columns[f]][:30]}'" for f, kind in layout.get("checks", {}).items()
               if columns[f] in filled and not CHECKS[kind](n.squash(filled[columns[f]]))]
        if not extra and not bad:
            return layout, ""
        why = why or "; ".join([f"unexpected value under '{c}'" for c in sorted(extra)] + bad)
    return None, why


def read(path: Path, config: dict, rules: dict, only: set[str] | None = None) -> tuple[list[Record], list[Change]]:
    text = path.read_bytes().decode("utf-8-sig")
    rows = list(csv.DictReader(text.splitlines(keepends=True)))
    if not rows:
        raise SystemExit(f"{path} has no rows")
    common = config["common"]
    missing = [c for c in list(common.values()) + ["Source"] if c not in rows[0]]
    if missing:
        raise SystemExit(f"{path} is missing the columns {missing}; nothing was read")
    records, changes, seen = [], [], set()
    for number, row in enumerate(rows, start=2):
        spec = config["source"].get(row["Source"])
        label = spec["label"] if spec else row["Source"] or "unknown list"
        if only and label not in only:
            continue
        key = f"{label}:{(row[common['source_id']] or '').strip() or f'row {number}'}"
        rec = Record(key, label, spec["rank"] if spec else 99, row)
        records.append(rec)
        if key in seen:
            rec.key = f"{key} (row {number})"
            rec.fatal = "row id is used twice in this list"
            continue
        seen.add(key)
        if None in row:
            rec.fatal = "row has more cells than the header"
            continue
        if not spec:
            rec.fatal = "list is not described in config/sources.toml"
            continue
        layout, why = pick_layout(row, spec["layout"])
        clean(rec, layout, common, rules, changes)
        if not layout:
            rec.fatal = f"columns do not match any known layout: {why}"
    return records, changes


def clean(rec: Record, layout: dict | None, common: dict, rules: dict, changes: list[Change]) -> None:
    values = {f: rec.raw.get(c) or "" for f, c in common.items() if f != "source_id"}
    if layout:
        for f, column in layout["fields"].items():
            values[f] = rec.raw.get(column) or ""
            if values[f].strip() and layout["name"] != "as labelled":
                changes.append(Change(rec.key, f, f"under '{column}'", n.squash(values[f]), f"column moved: {layout['name']}"))

    def note(f, before, after, rule):
        if after and n.squash(before) == after:
            rule = "spaces tidied"
        if before != after:
            changes.append(Change(rec.key, f, before, after, rule))

    for f, value in values.items():
        fixed, garbled = n.repair_text(value)
        if garbled:
            note(f, value, fixed, "garbled characters repaired")
        values[f] = fixed

    name, notes = n.read_name(values["name"])
    note("name", values["name"], name, "; ".join(notes) or "spaces tidied")
    rec.address, notes = n.read_address(values["address"])
    rec.issues += notes
    note("street", values["address"], rec.address.line, "address put in one format")
    zipcode, problem = n.read_zip(values["zip"], rules["zip"]["low"], rules["zip"]["high"])
    if not zipcode and (m := re.search(r"\bIL\.?\s+(\d{5})\b", values["address"])):
        zipcode, problem = n.read_zip(m[1], rules["zip"]["low"], rules["zip"]["high"])
        note("zip", values["zip"], zipcode, "zip taken from the address text")
    elif problem:
        rec.issues.append(problem)
        note("zip", values["zip"], "", problem)
    phone, problem = n.read_phone(values["phone"])
    if problem and problem != "area code missing":
        rec.issues.append(problem)
    note("phone", values["phone"], phone, problem if problem != "area code missing" else "phone put in one format")
    if values.get("fax", "").strip():
        fax, _ = n.read_phone(values["fax"])
        note("fax", values["fax"], fax, "phone put in one format")
        values["fax"] = fax
    if (site := n.squash(values.get("website", ""))) and not CHECKS["url"](site):
        rec.issues.append(f"website '{site}' is not a web address")
        note("website", site, "", "not a web address")
        values["website"] = ""
    values = {f: n.squash(v) for f, v in values.items() if f != "address"}
    for f in ("operator", "neighborhood", "contact"):
        if values.get(f, "").isupper():
            tidy, _ = n.read_name(values[f])
            note(f, values[f], tidy, f"{f} was all capitals")
            values[f] = tidy
    if values.get("email"):
        note("email", values["email"], values["email"].lower(), "email put in lower case")
        values["email"] = values["email"].lower()
    values |= {"name": name, "street": rec.address.line, "unit": rec.address.unit, "zip": zipcode, "phone": phone,
               "city": rec.address.city}
    if zipcode.startswith("606"):
        values["city"] = "Chicago"
    rec.values = {f: v for f, v in values.items() if v}
    if not name:
        rec.fatal = "no name"
    elif not rec.address.line:
        rec.fatal = "no usable street address" + (f": {rec.issues[0]}" if rec.issues else "")
