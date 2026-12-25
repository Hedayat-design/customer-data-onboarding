import csv
import json
import sqlite3

import pytest
from conftest import CPS, DFSS, NAEYC, ROOT, row

from onboard import crm, report
from onboard.__main__ import main
from onboard.match import number_slip, similar


def reasons(result):
    return sorted({p["reason"] for c in result.held for p in c.problems})


# ---------- columns that slid ----------

def test_each_row_finds_its_own_layout(desk):
    shifted = row(Source=DFSS) | {"Funded Enrollment": "Maple Trust", "Center Director": "www.maple.org", "ECE Available Programs": "Ann Lee"}
    straight = row("Oak Nursery", "200 S Oak St", phone="5550200", Source=DFSS) | {"Agency": "Oak Trust", "Website": "www.oak.org", "Executive Director": "Bo Kim"}
    values = [c["values"] for c in desk.rows(shifted, straight).run().plan["create"]]
    assert {(v["operator"], v["website"], v["executive_director"]) for v in values} == {
        ("Maple Trust", "www.maple.org", "Ann Lee"), ("Oak Trust", "www.oak.org", "Bo Kim")}


def test_a_row_that_fits_no_layout_is_quarantined(desk):
    r = desk.rows(row(Source=NAEYC) | {"Email Address": "someone@maple.org"}).run()
    assert not r.plan["create"] and "do not match any known layout" in r.unusable[0].fatal


def test_an_unknown_list_is_quarantined(desk):
    assert "not described" in desk.rows(row(Source="new list.csv")).run().unusable[0].fatal


# ---------- matching ----------

def test_same_place_spelled_differently_is_one_customer(desk):
    r = desk.rows(row("McCutcheon", "4846 N. Sheridan Rd", "60640", "5342680"),
                  row("CHICAGO PUBLIC SCHOOLS MCCUTCHEON MAIN, JOHN T.", "4846 N SHERIDAN", "60640", "5342680"),
                  row("Oak Nursery", "200 S Oak St", phone="5550200")).run()
    assert len(r.plan["create"]) == 2


def test_two_schools_that_share_a_house_number_stay_apart(desk):
    r = desk.rows(row("Chavez", "4747 S Marshfield", "60609", "5354600"), row("Hamline", "4747 S Bishop", "60609", "5354565")).run()
    assert len(r.plan["create"]) == 2 and not r.found.questions


def test_different_providers_in_one_building_stay_apart(desk):
    r = desk.rows(row("Easter Seals", "1001 W Roosevelt Rd", "60608", "4927402"), row("YMCA Duncan", "1001 W Roosevelt Rd", "60608", "7385443")).run()
    assert len(r.plan["create"]) == 2


@pytest.mark.parametrize("a, b", [
    (row("Hughes", "226 W 104th St"), row("Hughes", "240 W 104th St")),                         # moved, or two sites
    (row("Pickard", "2301 W 21st St"), row("Pickard", "2301 W 21st Pl")),                       # St or Pl
    (row("Bethel Child Care", "316 N Pulaski Rd"), row("Mary Crane Center", "316 N Pulaski Rd")),    # taken over?
    (row("Itsy Bitsy", "7419 S Cottage Grove"), row("Itsy Bitsy", "7411 S Cottage Grove")),     # one list, two entries
])
def test_doubtful_pairs_are_asked_about_and_neither_loads(desk, a, b):
    r = desk.rows(a, b).run()
    assert not r.plan["create"] and reasons(r) == ["possible duplicate"] and len(r.found.questions) == 1


def test_one_record_cannot_chain_two_different_customers_together(desk):
    # The first matches each of the others on its own, but those two share neither name nor phone.
    r = desk.rows(row("Maple Academy Oak Harbor", phone=""), row("Maple Academy", phone="5550101"), row("Oak Harbor", phone="5550102")).run()
    assert not any({"Maple Academy", "Oak Harbor"} <= {x.values["name"] for x in g} for g in r.found.groups)
    assert "matches one record but not the rest" in r.found.questions[0].answer.rule


def test_two_entries_in_one_list_are_not_joined_through_a_third_record(desk):
    r = desk.rows(row("Itsy Bitsy", "7419 S Cottage Grove"), row("Itsy Bitsy", "7411 S Cottage Grove"),
                  row("Itsy Bitsy", "7419 S Cottage Grove", Source=CPS)).run()
    assert not r.plan["create"] and len(r.found.questions) == 1


def test_order_of_rows_does_not_change_the_answer(desk):
    rows = [row("McCutcheon", "4846 N Sheridan", "60640", "5342680"), row("McCutcheon Main", "4846 N Sheridan Rd", "", "5342680"),
            row("McCutcheon", "4864 N Sheridan", "60640", "5342680"), row("Oak", "200 S Oak St", phone="5550200")]
    rows = [r | {"Id": str(i)} for i, r in enumerate(rows)]
    shape = lambda r: sorted(sorted(x.key for x in g) for g in r.found.groups)
    assert shape(desk.rows(*rows).run()) == shape(desk.rows(*reversed(rows)).run())


def test_small_comparisons():
    assert similar("michigan", "michgan") > 0.95 > similar("bishop", "marshfield")
    assert number_slip("4846", "4864") and number_slip("1124", "1134") and not number_slip("1420", "1504")


# ---------- decisions people make ----------

def test_a_persons_answer_settles_the_question(desk):
    desk.rows(row("Hughes", "226 W 104th St"), row("Hughes", "240 W 104th St"))
    desk.decide("matches", "ECE Chicago:0,ECE Chicago:1,same,Asha,")
    assert len(desk.run().plan["create"]) == 1
    desk.decide("matches", "ECE Chicago:0,ECE Chicago:1,different,Asha,")
    r = desk.run()
    assert len(r.plan["create"]) == 2 and not r.found.questions


def test_a_decision_needs_a_name_and_must_not_contradict(desk):
    desk.rows(row())
    desk.decide("matches", "a,b,same,,")
    with pytest.raises(SystemExit, match="who decided"):
        desk.run()
    desk.decide("matches", "a,b,same,Asha,", "b,a,different,Ravi,")
    with pytest.raises(SystemExit, match="both same and different"):
        desk.run()


def test_a_fix_releases_the_customer_and_beats_a_tie(desk):
    desk.rows(row(zip="60601"), row(zip="60602"))
    assert reasons(desk.run()) == ["zip codes disagree"]
    desk.decide("fixes", "ECE Chicago:0,zip,60602,Asha,")
    assert desk.run().plan["create"][0]["values"]["zip"] == "60602"
    desk.rows(row(zip="60601"), row(zip="60602"))
    desk.decide("fixes", "ECE Chicago:0,zip,60601,Asha,")
    assert desk.run().plan["create"][0]["values"]["zip"] == "60601"


def test_a_fix_can_rescue_an_unreadable_address(desk):
    desk.rows(row(address="69th and Sangamon"))
    assert len(desk.run().unusable) == 1
    desk.decide("fixes", "ECE Chicago:0,street,6901 S Sangamon St,Asha,")
    assert desk.run().plan["create"][0]["values"]["street"] == "6901 S Sangamon St"


# ---------- required fields ----------

def test_missing_details_hold_a_customer_unless_another_list_has_them(desk):
    assert reasons(desk.rows(row(zip="", phone="")).run()) == ["no phone or email", "zip missing"]
    assert len(desk.rows(row(zip=""), row(phone="")).run().plan["create"]) == 1


def test_a_zip_is_suggested_only_when_both_neighbours_agree(desk):
    r = desk.rows(row("A", "100 N Elm St"), row("B", "200 N Elm St", phone="5550200"), row("C", "150 N Elm St", "", "5550300"),
                  row("D", "250 N Elm St", "", "5550400"), row("E", "300 N Elm St", "60602", "5550500")).run()
    assert {c.values["name"]: c.problems[0]["suggestion"] for c in r.held} == {"C": "60601", "D": ""}


# ---------- the CRM ----------

def test_loading_twice_changes_nothing(desk):
    desk.rows(row(), row("Oak", "200 S Oak St", phone="5550200")).load()
    r = desk.run()
    assert not r.plan["create"] and not r.plan["update"] and len(r.plan["unchanged"]) == 2


def test_an_edit_made_in_the_crm_survives(desk):
    desk.rows(row()).load()
    with sqlite3.connect(desk.crm) as db:
        db.execute("update customers set phone = '312-555-9999'")
    r = desk.run()
    assert not r.plan["update"] and r.plan["kept_edits"][0]["crm"] == "312-555-9999"


def test_a_new_list_is_checked_against_customers_already_in_the_crm(desk):
    desk.rows(row()).load()
    r = desk.rows(row("Maple Street Nursery Inc", Id="77", Fax="")).run()
    assert not r.plan["create"] and r.plan["unchanged"][0]["new_records"] == ["ECE Chicago:77"]


def test_customers_separate_in_the_crm_are_never_joined_silently(desk):
    desk.rows(row("Hughes", "226 W 104th St"), row("Hughes", "240 W 104th St"))
    desk.decide("matches", "ECE Chicago:0,ECE Chicago:1,different,Asha,")
    desk.load()
    desk.decide("matches", "ECE Chicago:0,ECE Chicago:1,same,Asha,")
    assert reasons(desk.run()) == ["would join customers already separate in the CRM"]


def test_a_failed_load_leaves_the_crm_as_it_was(desk):
    desk.rows(row()).load()
    plan = desk.rows(row(), row("Oak", "200 S Oak St", phone="5550200")).run().plan
    plan["create"].append({"id": "C-bad", "values": {"name": "No zip", "street": "1 A St"}, "records": [], "new_records": []})
    with pytest.raises(sqlite3.IntegrityError):
        crm.load(desk.crm, plan, "x", "tester")
    assert len(desk.customers()) == 1


def test_undo_puts_everything_back(desk):
    desk.rows(row(zip="60601")).load()
    before = crm.snapshot(desk.crm)
    desk.rows(row(), row("Oak", "200 S Oak St", phone="5550200"), row(Source=CPS, Id="9") | {"Program Name": "Head Start"}).load()
    assert crm.snapshot(desk.crm) != before
    crm.undo(desk.crm)
    assert crm.snapshot(desk.crm) == before


def test_undo_refuses_when_someone_has_edited_since(desk):
    desk.rows(row()).load()
    with sqlite3.connect(desk.crm) as db:
        db.execute("update customers set contact = 'Ann Lee'")
    with pytest.raises(SystemExit, match="edited"):
        crm.undo(desk.crm)
    assert len(desk.customers()) == 1


# ---------- command line and report ----------

def test_nothing_loads_without_approval_of_this_exact_plan(desk):
    go = lambda *a: main(["--root", str(desk.root), *a])
    desk.rows(row())
    go("run", "--input", str(desk.input))
    with pytest.raises(SystemExit, match="not been approved"):
        go("load")
    go("approve", "--by", "Asha")
    path = desk.root / "out" / "plan.json"
    plan = json.loads(path.read_text(encoding="utf-8"))
    plan["create"][0]["values"]["phone"] = "000-0000"
    path.write_text(json.dumps(plan), encoding="utf-8")
    with pytest.raises(SystemExit, match="not been approved"):
        go("load")
    go("run", "--input", str(desk.input))
    go("approve", "--by", "Asha")
    go("load")
    assert len(desk.customers()) == 1


def test_a_plan_made_before_the_crm_changed_is_refused(desk):
    plan = desk.rows(row()).run().plan
    desk.load()
    with pytest.raises(SystemExit, match="changed since"):
        crm.load(desk.crm, plan, "x", "tester")


def test_report_cannot_be_broken_by_what_is_in_the_data(desk):
    r = desk.rows(row("=HYPERLINK(1)</script><script>alert(1)</script>", phone="", zip="")).run()
    report.write(r, desk.root / "out", "d" * 64, {"matches.csv": "", "fixes.csv": ""})
    assert "<script>alert" not in (desk.root / "out/report.html").read_text(encoding="utf-8")
    with (desk.root / "out/quarantine.csv").open(encoding="utf-8-sig", newline="") as f:
        assert all(line["customer"].startswith("'=") for line in csv.DictReader(f))


# ---------- the real file, when it has been downloaded ----------

real = ROOT / "data/csv_example_messy_input.csv"


@pytest.mark.skipif(not real.exists(), reason="run: python -m onboard fetch")
def test_the_real_file(tmp_path):
    from onboard.evaluate import evaluate, read_key
    from onboard.pipeline import run
    from onboard.sources import load_config
    r = run(real, ROOT, tmp_path / "crm.db")
    assert len(r.records) == 3337 and len(r.unusable) <= 4
    truth = read_key(ROOT / "data/csv_example_input_with_true_ids.csv", load_config(ROOT / "config/sources.toml"))
    s = evaluate(r.records, truth, load_config(ROOT / "config/rules.toml"), "test")["this matcher"]
    assert s["precision"] > 0.98 and s["recall"] > 0.91
