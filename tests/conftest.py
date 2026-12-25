import csv
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HEADER = ("Id,Source,Site name,Address,Zip,Phone,Fax,Program Name,Length of Day,IDHS Provider ID,Agency,Neighborhood,Funded Enrollment,"
          "Program Option,Number per Site EHS,Number per Site HS,Director,Head Start Fund,Eearly Head Start Fund,CC fund,Progmod,Website,"
          "Executive Director,Center Director,ECE Available Programs,NAEYC Valid Until,NAEYC Program Id,Email Address,"
          "Ounce of Prevention Description,Purple binder service type,Column,Column2").split(",")
CPS, DFSS, NAEYC, ECE = ("CPS_Early_Childhood_Portal_scrape.csv", "DFSS_AgencySiteLies_2012.csv", "NAEYC_accreditation.csv",
                         "ECE Chicago Find a School scrape.csv")


@pytest.fixture
def desk(tmp_path):
    """A small project folder with invented rows, so no test needs the download."""
    shutil.copytree(ROOT / "config", tmp_path / "config")
    (tmp_path / "decisions").mkdir()
    (tmp_path / "data").mkdir()

    class Desk:
        root, crm, input = tmp_path, tmp_path / "crm.db", tmp_path / "data" / "in.csv"

        def rows(self, *rows):
            with self.input.open("w", encoding="utf-8", newline="") as f:
                out = csv.DictWriter(f, HEADER, restval="")
                out.writeheader()
                for i, r in enumerate(rows):
                    out.writerow({"Id": str(i), "Source": ECE} | r)
            return self

        def run(self, only=None):
            from onboard.pipeline import run
            return run(self.input, self.root, self.crm, only)

        def load(self):
            from onboard import crm
            plan = self.run().plan
            return crm.load(self.crm, plan, str(id(plan)), "tester")

        def decide(self, name, *lines):
            head = {"matches": "record_a,record_b,decision,decided_by,note", "fixes": "record,field,value,decided_by,note"}[name]
            (self.root / "decisions" / f"{name}.csv").write_text("\n".join([head, *lines]) + "\n", encoding="utf-8")

        def customers(self):
            from onboard import crm
            return crm.snapshot(self.crm)["customers"]
    return Desk()


def row(name="Maple Street Nursery", address="100 N Maple St", zip="60601", phone="5550100", **more):
    return {"Site name": name, "Address": address, "Zip": zip, "Phone": phone} | more
