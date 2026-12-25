import pytest

from onboard import normalize as n


@pytest.mark.parametrize("raw, line", [
    ("4846 N. Sheridan Rd ", "4846 N Sheridan Rd"),
    ("4846 N SHERIDAN ", "4846 N Sheridan"),
    ("1 North Ogden Avenue", "1 N Ogden Ave"),
    ("5251 W North Ave", "5251 W North Ave"),
    ("8300 S. St Louis Ave.", "8300 S St Louis Ave"),
    ("10810 S. Ave. H", "10810 S Ave H"),
    ("4910 S. DR MARTIN LUTHER KING JRDrive", "4910 S King Dr"),
    ("8121 S. King Drive", "8121 S King Dr"),
    ("3012 16 E 92ND ST", "3012-3016 E 92nd St"),
    ("1333-45 W. Argyle", "1333-1345 W Argyle"),
    ("4800-60th Street\nMoline", "4800 60th St"),
    ("Hayes Center\n4859 S. Wabash\n", "4859 S Wabash"),
    ("125 South Wacker Drive 14th Floor", "125 S Wacker Dr"),
])
def test_addresses_come_out_in_one_format(raw, line):
    assert n.read_address(raw)[0].line == line


@pytest.mark.parametrize("raw", ["P.O. Box 1128\nLake Villa", "69th and Sangamon", "9912 S. Avenue", "27 Washington Oak Park IL 60302", ""])
def test_an_address_that_cannot_be_read_stays_empty(raw):
    assert n.read_address(raw)[0].line == ""


def test_city_and_floor_are_told_apart():
    assert n.read_address("1840 Asbury Avenue Evanston")[0].city == "Evanston"
    assert n.read_address("7411 South Cottage Grove Ave. Ground Floor")[0].city == ""


def test_text_garbled_twice_is_repaired():
    assert n.repair_text("Aunt Martha‚Äö√Ñ√¥s") == ("Aunt Martha's", True)
    assert n.repair_text("El Niño") == ("El Niño", False)
    assert n.repair_text("Children?s Center") == ("Children's Center", True)
    assert n.repair_text("El Hogar del Ni?o") == ("El Hogar del Ni?o", False)


@pytest.mark.parametrize("raw, phone", [("5346361", "534-6361"), ("(773) 534-6361", "773-534-6361"), ("77352211561150", "773-522-1156"),
                                        ("9.99E+12", ""), ("12345", ""), ("", "")])
def test_phones(raw, phone):
    assert n.read_phone(raw)[0] == phone


def test_a_missing_area_code_is_never_filled_in():
    assert n.read_phone("5346361") == ("534-6361", "area code missing")


@pytest.mark.parametrize("raw, zipcode", [("60640", "60640"), ("60640-1234", "60640"), ("6100", ""), ("81559", ""), ("", "")])
def test_zips(raw, zipcode):
    assert n.read_zip(raw)[0] == zipcode


def test_capitals_are_tidied_without_breaking_initials():
    assert n.read_name("YMCA OF METROPOLITAN CHICAGO GARFIELD")[0] == "YMCA of Metropolitan Chicago Garfield"
    assert n.read_name("ADA S. MCKINLEY CHILDREN'S CENTER")[0] == "Ada S. McKinley Children's Center"
