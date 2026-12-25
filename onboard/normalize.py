"""Turn messy text into comparable values. Every function returns the value and what it had to do.

Nothing here guesses. A value that cannot be read is returned empty, with a note saying why.
"""
import re
from dataclasses import dataclass

TYPES = {
    "st": "St", "street": "St", "str": "St", "steet": "St", "ave": "Ave", "av": "Ave", "avenue": "Ave", "aveune": "Ave",
    "rd": "Rd", "road": "Rd", "blvd": "Blvd", "boulevard": "Blvd", "bld": "Blvd", "blv": "Blvd", "bl": "Blvd", "pl": "Pl", "place": "Pl",
    "dr": "Dr", "drive": "Dr", "ct": "Ct", "court": "Ct", "pkwy": "Pkwy", "parkway": "Pkwy", "ln": "Ln", "lane": "Ln",
    "ter": "Ter", "terrace": "Ter", "tr": "Ter", "hwy": "Hwy", "highway": "Hwy", "sq": "Sq", "square": "Sq", "plaza": "Plz", "plz": "Plz",
    "way": "Way", "cir": "Cir", "circle": "Cir",
}
DIRECTIONS = {"n": "N", "s": "S", "e": "E", "w": "W", "north": "N", "south": "S", "east": "E", "west": "W",
              "no": "N", "so": "S"}
UNIT = re.compile(r"(?:,|\s)\s*(?:suite|ste|unit|apt|room|rm|bldg|building)\b\.?\s*#?\s*[\w-]*|\s#\s*[\w-]+"
                  r"|(?:,|\s)\s*floor\s+\d+|\bm\W?c\W?\s*\d{3}\b"
                  r"|(?:,|\s)\s*(?:\d+(?:st|nd|rd|th)|first|second|third|lower|main)\s+(?:floor|fl|level)\b\.?", re.I)
PO_BOX = re.compile(r"p\.?\s*o\.?\s*box\s*\d+", re.I)
CHICAGO_AREA = ("312", "773", "872", "708", "847", "224", "630", "331", "815", "779")


def repair_text(text: str) -> tuple[str, bool]:
    """Undo text saved in the wrong encoding, possibly twice, and tidy the spaces."""
    fixed = text
    for _ in range(3):
        if fixed.isascii():
            break
        try:
            again = fixed.encode("mac_roman").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            break
        fixed = again
    fixed = re.sub(r"(?<=[a-z])\?s\b", "'s", fixed)      # "Children?s" can only be an apostrophe; "Ni?o" is left alone
    garbled = fixed != text
    fixed = fixed.replace("\u2019", "'").replace("\u2018", "'").replace("\u2020", " ").replace("\xa0", " ").replace("\xac", " ")
    return fixed, garbled


def squash(text: str) -> str:
    return " ".join(text.split())


@dataclass(frozen=True)
class Address:
    number: str = ""
    number_to: str = ""      # end of a range such as 1234-40
    direction: str = ""
    street: str = ""         # lower case, without the type
    type: str = ""
    unit: str = ""
    city: str = ""

    @property
    def line(self) -> str:
        """The address as it should read in the CRM."""
        if not (self.number and self.street):
            return ""
        number = f"{self.number}-{self.number_to}" if self.number_to else self.number
        street = " ".join(w if re.match(r"\d", w) else re.sub(r"^Mc(\w)", lambda m: "Mc" + m[1].upper(), w.capitalize()) for w in self.street.split())
        return squash(f"{number} {self.direction} {street} {self.type}")


def read_address(raw: str) -> tuple[Address, list[str]]:
    notes = []
    lines = [squash(x).strip(" ,") for x in raw.split("\n")]
    lines = [x for x in lines if x]
    # The street line is the first one that starts with a number; what comes before it is a building name.
    at = next((i for i, x in enumerate(lines) if re.match(r"\d", x)), None)
    if at is None:
        if any(PO_BOX.search(x) for x in lines):
            return Address(city=_city(lines[1:])), ["post office box, not a street address"]
        return Address(), ["no street number"] if lines else []
    if at:
        notes.append("text before the street address left out")
    street, rest = lines[at], lines[at + 1:]
    units = [m.group().strip(" ,") for m in UNIT.finditer(street)]
    street = UNIT.sub(" ", street)
    units += [x for x in rest if UNIT.search(" " + x) and not re.search(r"\bIL\b", x)]
    rest = [x for x in rest if x not in units and not PO_BOX.search(x)]
    street, located = re.subn(r",?\s+IL\b\.?\s*(\d{5})?\s*$", "", street)
    street = re.sub(r"^(\d+)\s*\W+\s*-\s*(\d+)", r"\1-\2", street)          # "3416 ? -18"
    street = re.sub(r"\b(\d+)\s+(nd|rd|th)\b", r"\1\2", street, flags=re.I)
    street = re.sub(r"\b(\d+)\s+(st|nd|rd|th)\b(?=\s+(?:st|street|pl|place|ave|avenue)\b|\s*$)", r"\1\2", street, flags=re.I)
    words = re.sub(r"[^\w\s/-]", " ", street.replace("'", "")).lower().replace("_", " ").split()

    number, number_to = words.pop(0), ""
    if re.fullmatch(r"\d+(st|nd|rd|th)", number) and words and words[0] in ("and", "at"):
        return Address(), ["a street corner, not an address"]
    m = re.fullmatch(r"(\d+)-(\d+)(st|nd|rd|th)", number)              # "4800-60th Street"
    if m:
        number = m[1]
        words.insert(0, m[2] + m[3])
    elif m := re.fullmatch(r"(\d+)[-/](\d+)", number):                  # "1234-40"
        number, number_to = m[1], m[2]
    elif m := re.fullmatch(r"(\d+)([nsew])", number):                    # "4910S"
        number = m[1]
        words.insert(0, m[2])
    elif m := re.match(r"\d+", number):
        number = m[0]
    if not number_to and len(words) > 2 and words[0].isdigit() and words[1] in DIRECTIONS:   # "3012 16 E 92ND"
        number_to = words.pop(0)
    if number_to and len(number_to) < len(number):
        number_to = number[: len(number) - len(number_to)] + number_to
    words = " ".join(words).replace("-", " ").replace("/", " ").split()

    direction = ""
    after = words[1:-1] if words and words[-1] in TYPES else words[1:]
    if words and words[0] in DIRECTIONS and after:
        direction = DIRECTIONS[words.pop(0)]
    elif words and (m := re.fullmatch(r"([nsew])(\d+(?:st|nd|rd|th))", words[0])):   # "W87th"
        direction = DIRECTIONS[m[1]]
        words[0] = m[2]
    kind, city, extra = "", _city(rest), ""
    if "king" in words:                              # several spellings of Dr Martin Luther King Jr Drive
        words, kind = ["king"], "Dr"
    for i in range(len(words) - 1, 0, -1):          # last type word, never the first word ("St. Louis Ave")
        if words[i] in TYPES:
            tail = words[i + 1:]
            kind, words = TYPES[words[i]], words[:i]
            if len("".join(tail)) > 4 and all(w.isalpha() for w in tail) and "floor" not in tail:
                city = city or " ".join(tail).title()
            else:
                extra = " ".join(tail)
            break
    if len(words) > 1 and words[0] in TYPES and len(words[1]) == 1:      # "Avenue H"
        words[0] = TYPES[words[0]].lower()
    if len(words) > 1 and words[-1] == "chicago":
        words, city = words[:-1], city or "Chicago"
    if len(words) > 1 and (m := re.fullmatch(r"([a-z ]+?) (n? ?\d+)", " ".join(words))):    # "lasalle n201"
        words, extra = m[1].split(), m[2]
    if located and not kind:
        return Address(), ["street and city run together"]
    if words == ["n"]:
        words = ["north"]
    if words and words[0] == "saint":
        words[0] = "st"
    if len(words) == 1:
        words = [re.sub(r"^(\d+)(st|nd|rd|th)?\w?$", _ordinal, words[0])]
    if not words or words[0] in ("s", "e", "w"):
        return Address(), ["street name missing"]
    if extra:
        units.append(extra)
    return Address(number, number_to, direction, " ".join(words), kind, ", ".join(units), city), notes


def _ordinal(m) -> str:
    n = int(m[1])
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def _city(lines: list[str]) -> str:
    for line in lines:
        name = re.sub(r",?\s*\bIL\b.*$|\d.*$", "", line).strip(" ,")
        if name and not PO_BOX.search(name):
            return name
    return ""


def read_zip(raw: str, low: int = 60001, high: int = 62999) -> tuple[str, str]:
    text = raw.strip()
    if not text:
        return "", ""
    m = re.fullmatch(r"(\d{5})(?:-?\d{4})?", text)
    if not m:
        return "", f"zip '{text}' is not five digits"
    if not low <= int(m[1]) <= high:
        return "", f"zip {m[1]} is not in Illinois"
    return m[1], ""


def read_phone(raw: str) -> tuple[str, str]:
    """Return '312-555-0100', or '555-0100' when the list left out the area code. Never fills one in."""
    digits = re.sub(r"\D", "", raw)
    if not digits:
        return "", f"phone '{squash(raw)}' has no digits" if raw.strip() else ""
    note = ""
    if len(digits) == 11 and digits[0] == "1":
        digits = digits[1:]
    if len(digits) > 10:
        if not digits.startswith(CHICAGO_AREA):
            return "", f"phone '{raw.strip()}' is too long to read"
        note = f"phone had extra digits after the number: {digits[10:]}"
        digits = digits[:10]
    if len(digits) == 10:
        return f"{digits[:3]}-{digits[3:6]}-{digits[6:]}", note
    if len(digits) == 7:
        return f"{digits[:3]}-{digits[3:]}", "area code missing"
    return "", f"phone '{raw.strip()}' has {len(digits)} digits"


def local_phone(phone: str) -> str:
    """The last seven digits: all that can be compared when most lists dropped the area code."""
    return re.sub(r"\D", "", phone)[-7:]


SMALL = {"of", "and", "the", "for", "at", "in", "on"}
KEEP_UPPER = {"YMCA", "CPC", "SGA", "II", "III", "IV", "VI", "VII", "ABLA", "ABC", "CPS", "UNO", "PCC", "YWCA", "EHS", "HS", "IIT", "UIC", "FCCH", "UNO"}
NOT_INITIALS = {"DR", "MT", "ST", "JR", "SR", "MR", "MRS", "MS", "NTH", "BLVD", "SCH", "CTR", "TH", "ND", "RD"}


def _capital(word: str) -> str:
    def one(m):
        w = m[0]
        if w in KEEP_UPPER or (2 <= len(w) <= 5 and not re.search(r"[AEIOUY]", w) and w not in NOT_INITIALS):
            return w
        w = w.capitalize()
        return "Mc" + w[2:].capitalize() if re.match(r"Mc[a-z]{3}", w) else w
    return re.sub(r"[A-Z]+('[A-Z]\b)?", one, word)


def read_name(raw: str) -> tuple[str, list[str]]:
    notes = []
    name = squash(re.sub(r"\((?:delegate|partner|directly operated programs?)\)", " - ", raw, flags=re.I)).strip(" -,")
    name = squash(re.sub(r"\s+-\s+(?:-\s+)?", " - ", name))
    parts = name.split(" - ")
    if len(parts) == 2 and parts[0].lower().replace("&", "and") == parts[1].lower().replace("&", "and"):
        name = parts[0]
        notes.append("name was repeated twice")
    if name.isupper() and len(name) > 4:
        words = []
        for i, w in enumerate(name.split()):
            bare = re.sub(r"\W", "", w)
            words.append(w.lower() if i and bare.lower() in SMALL else _capital(re.sub(r"(?<=\d)[A-Z]+", lambda m: m[0].lower(), w)))
        name = " ".join(words)
        notes.append("name was all capitals")
    return name, notes
