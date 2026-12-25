"""A local stand-in for the CRM: same promises a real one needs, in one SQLite file.

It refuses a customer without the required fields, remembers which list row became which customer, remembers
what WE wrote so a person's later edit is never overwritten, and can undo the last load.
"""
import hashlib
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from .merge import FIELDS

SCHEMA = f"""
create table if not exists customers (id text primary key, {', '.join(f'{f} text' for f in FIELDS)},
    check (trim(coalesce(name, '')) <> '' and trim(coalesce(street, '')) <> ''),
    check (length(zip) = 5), check (coalesce(phone, email) is not null));
create table if not exists source_links (record text primary key, customer_id text not null references customers(id));
create table if not exists loaded_values (customer_id text, field text, value text, primary key (customer_id, field));
create table if not exists loads (id integer primary key, digest text unique, approved_by text, loaded_at text, undone_at text);
create table if not exists history (load_id integer, customer_id text, field text, before text, after text, loaded_before text);
create table if not exists new_links (load_id integer, record text, customer_id text);
"""


def connect(path: Path) -> sqlite3.Connection:
    db = sqlite3.connect(path, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    db.execute("pragma foreign_keys = on")
    return db


def snapshot(path: Path) -> dict:
    """Everything the planner needs to know about the CRM, plus a fingerprint to notice later changes."""
    if not path.exists():
        customers, links, loaded = {}, {}, {}
    else:
        with closing(connect(path)) as db:
            customers = {r["id"]: {f: r[f] for f in FIELDS if r[f]} for r in db.execute("select * from customers order by id")}
            links = {r["record"]: r["customer_id"] for r in db.execute("select * from source_links order by record")}
            loaded = {}
            for r in db.execute("select * from loaded_values order by customer_id, field"):
                loaded.setdefault(r["customer_id"], {})[r["field"]] = r["value"]
    state = json.dumps([customers, links, loaded], sort_keys=True)
    return {"customers": customers, "links": links, "loaded": loaded,
            "fingerprint": hashlib.sha256(state.encode()).hexdigest()}


def load(path: Path, plan: dict, digest: str, approved_by: str) -> dict:
    if snapshot(path)["fingerprint"] != plan["crm_fingerprint"]:
        raise SystemExit("The CRM has changed since this plan was made. Run the pipeline again and approve the new plan.")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with closing(connect(path)) as db:
        db.execute("begin immediate")
        try:
            before = db.execute("select count(*) from customers").fetchone()[0]
            load_id = db.execute("insert into loads (digest, approved_by, loaded_at) values (?, ?, ?)",
                                 (digest, approved_by, now)).lastrowid
            for c in plan["create"]:
                values = c["values"]
                db.execute(f"insert into customers (id, {', '.join(values)}) values (?{', ?' * len(values)})",
                           (c["id"], *values.values()))
                for f, v in values.items():
                    _remember(db, load_id, c["id"], f, None, v, None)
            for c in plan["update"]:
                for f, (old, new) in c["changes"].items():
                    if f not in FIELDS:
                        raise ValueError(f"unknown field {f}")
                    known = db.execute("select value from loaded_values where customer_id = ? and field = ?", (c["id"], f)).fetchone()
                    db.execute(f"update customers set {f} = ? where id = ?", (new, c["id"]))
                    _remember(db, load_id, c["id"], f, old, new, known and known["value"])
            for c in plan["create"] + plan["update"] + plan["unchanged"]:
                for record in c["new_records"]:
                    db.execute("insert into source_links values (?, ?)", (record, c["id"]))
                    db.execute("insert into new_links values (?, ?, ?)", (load_id, record, c["id"]))
            after = db.execute("select count(*) from customers").fetchone()[0]
            if after != before + len(plan["create"]):
                raise ValueError(f"expected {before + len(plan['create'])} customers after the load, found {after}")
            wanted = {(c["id"], f): v for c in plan["create"] for f, v in c["values"].items()}
            wanted |= {(c["id"], f): new for c in plan["update"] for f, (_, new) in c["changes"].items()}
            rows = {r["id"]: r for r in db.execute("select * from customers")}
            wrong = [k for k, v in wanted.items() if rows[k[0]][k[1]] != v]
            if wrong:
                raise ValueError(f"{len(wrong)} values read back differently from the plan")
            db.execute("commit")
        except Exception:
            db.execute("rollback")
            raise
    return {"created": len(plan["create"]), "updated": len(plan["update"]), "customers": after}


def _remember(db, load_id, customer, f, before, after, loaded_before):
    db.execute("insert into history values (?, ?, ?, ?, ?, ?)", (load_id, customer, f, before, after, loaded_before))
    db.execute("insert or replace into loaded_values values (?, ?, ?)", (customer, f, after))


def undo(path: Path) -> dict:
    """Take back the last load, unless someone has edited what it wrote."""
    if not path.exists():
        raise SystemExit("There is no CRM file, so nothing to undo.")
    with closing(connect(path)) as db:
        db.execute("begin immediate")
        try:
            last = db.execute("select id from loads where undone_at is null order by id desc").fetchone()
            if not last:
                raise SystemExit("Nothing to undo.")
            rows = db.execute("select * from history where load_id = ?", (last["id"],)).fetchall()
            created = {r["customer_id"] for r in rows if r["field"] == "name" and r["before"] is None}
            now = {r["id"]: r for r in db.execute("select * from customers")}
            wrote = {(r["customer_id"], r["field"]): r["after"] for r in rows}
            edited = {k[0] for k, v in wrote.items() if k[0] not in now or now[k[0]][k[1]] != v}
            edited |= {c for c in created if c in now for f in FIELDS if now[c][f] and (c, f) not in wrote}
            if edited:
                raise SystemExit(f"Not undone: {len(edited)} customers were edited in the CRM since: {', '.join(sorted(edited)[:5])}")
            db.execute("delete from source_links where record in (select record from new_links where load_id = ?)", (last["id"],))
            db.execute("delete from new_links where load_id = ?", (last["id"],))
            for r in rows:
                key = (r["customer_id"], r["field"])
                if r["customer_id"] not in created:
                    db.execute(f"update customers set {r['field']} = ? where id = ?", (r["before"], r["customer_id"]))
                if r["loaded_before"] is None:
                    db.execute("delete from loaded_values where customer_id = ? and field = ?", key)
                else:
                    db.execute("update loaded_values set value = ? where customer_id = ? and field = ?", (r["loaded_before"], *key))
            db.executemany("delete from customers where id = ?", [(c,) for c in created])
            db.execute("update loads set undone_at = ?, digest = digest || ' undone ' || id where id = ?",
                       (datetime.now(timezone.utc).isoformat(timespec="seconds"), last["id"]))
            db.execute("commit")
        except BaseException:
            db.execute("rollback")
            raise
    return {"removed": len(created), "restored": len({r["customer_id"] for r in rows} - created)}
