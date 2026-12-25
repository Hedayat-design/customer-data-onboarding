"""Decide which records are the same customer.

A customer is one provider at one place. Each pair of records gets one of three answers:

    same       merged automatically
    ask        looks possible; a person decides, and neither side is loaded until they do
    different  left apart

Every "same" and every "ask" names the rule and the evidence. Nothing here reads the answer key.
"""
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass

from .normalize import Address, local_phone
from .sources import Record

SAME, ASK, DIFFERENT = "same", "ask", "different"


# ---------- comparing single values ----------

def similar(a: str, b: str) -> float:
    """Jaro-Winkler similarity: 1 for equal, forgiving of a typo, stricter at the start of the word."""
    if a == b:
        return 1.0
    if not a or not b:
        return 0.0
    reach = max(max(len(a), len(b)) // 2 - 1, 0)
    hit_a, hit_b = [False] * len(a), [False] * len(b)
    for i, ch in enumerate(a):
        for j in range(max(0, i - reach), min(len(b), i + reach + 1)):
            if not hit_b[j] and b[j] == ch:
                hit_a[i] = hit_b[j] = True
                break
    m = sum(hit_a)
    if not m:
        return 0.0
    x = [c for c, h in zip(a, hit_a) if h]
    y = [c for c, h in zip(b, hit_b) if h]
    swaps = sum(p != q for p, q in zip(x, y)) / 2
    jaro = (m / len(a) + m / len(b) + (m - swaps) / m) / 3
    prefix = next((i for i, (p, q) in enumerate(zip(a[:4], b[:4])) if p != q), min(4, len(a), len(b)))
    return jaro + prefix * 0.1 * (1 - jaro)


WORDS = {"&": "and", "assoc": "association", "assn": "association", "comm": "community", "ctr": "center", "centre": "center",
         "cntr": "center", "elem": "elementary", "sch": "school", "acad": "academy", "dev": "development", "saint": "st",
         "svcs": "services", "service": "services", "srvcs": "services", "metro": "metropolitan", "cps": "chicago public schools",
         "childrens": "children", "daycare": "day care", "childcare": "child care", "preschool": "pre school", "pre-k": "prek",
         "ii": "2", "iii": "3", "iv": "4", "i": "1"}
IGNORE = {"the", "of", "and", "for", "at", "in", "a", "inc", "llc", "ltd", "corp", "co", "nfp", "site", "s"}


def name_words(name: str) -> tuple[str, ...]:
    text = re.sub(r"'s\b", "s", name.lower())
    words = re.sub(r"[^a-z0-9&-]+", " ", text.replace("-", " ")).split()
    words = " ".join(WORDS.get(w, w) for w in words).split()
    return tuple(dict.fromkeys(w for w in words if w not in IGNORE and (len(w) > 1 or w.isdigit())))


def joined(x: tuple[str, ...], y: tuple[str, ...]) -> tuple[str, ...]:
    """'De Priest' against 'Depriest': close the gap when the other name has the words as one."""
    out, i = [], 0
    while i < len(x):
        if i + 1 < len(x) and x[i] + x[i + 1] in y:
            out.append(x[i] + x[i + 1])
            i += 2
        else:
            out.append(x[i])
            i += 1
    return tuple(out)


def same_street(a: Address, b: Address, typo: float) -> bool:
    if a.direction and b.direction and a.direction != b.direction:
        return False
    x, y = a.street.replace(" ", ""), b.street.replace(" ", "")
    if x == y:
        return not (a.type and b.type and a.type != b.type and x[:1].isdigit())      # 24th St is not 24th Pl
    if x[:1].isdigit() or y[:1].isdigit():
        return False
    return similar(x, y) >= typo


def same_number(a: Address, b: Address) -> bool:
    if a.number == b.number:
        return True
    for one, other in ((a, b), (b, a)):
        if one.number_to and int(one.number) <= int(other.number) <= int(one.number_to) \
                and int(one.number) % 2 == int(other.number) % 2:
            return True
    return False


def number_slip(a: str, b: str) -> bool:
    """One digit wrong, missing or added, or two digits swapped."""
    if len(a) == len(b):
        wrong = [i for i in range(len(a)) if a[i] != b[i]]
        return len(wrong) == 1 or (len(wrong) == 2 and wrong[1] == wrong[0] + 1
                                   and a[wrong[0]] == b[wrong[1]] and a[wrong[1]] == b[wrong[0]])
    short, long = sorted((a, b), key=len)
    return len(long) == len(short) + 1 and any(long[:i] + long[i + 1:] == short for i in range(len(long)))


# ---------- comparing records ----------

@dataclass(frozen=True)
class Answer:
    verdict: str
    rule: str = ""
    detail: str = ""
    strength: float = 0.0


class Matcher:
    def __init__(self, records: list[Record], rules: dict):
        self.rule = rules["matching"]
        self.words = {r.key: name_words(r.values["name"]) for r in records}
        seen = Counter(w for words in {(self.words[r.key]) for r in records} for w in set(words))
        total = len({self.words[r.key] for r in records}) or 1
        # A word most customers share ("center") counts for little; a rare one ("Tepeyac") for a lot.
        self.weight = {w: math.log((total + 1) / (n + 0.5)) for w, n in seen.items()}
        places = defaultdict(set)
        for r in records:
            if r.values.get("phone"):
                places[local_phone(r.values["phone"])].add((r.address.number, r.address.street))
        self.switchboard = {p for p, at in places.items() if len(at) > 3}

    def names(self, a: Record, b: Record) -> tuple[float, float]:
        """(how much of the shorter name is in the longer one, how much the two names share overall)"""
        x, y = self.words[a.key], self.words[b.key]
        if not x or not y:
            return 0.0, 0.0
        x, y = joined(x, y), joined(y, x)
        wx, wy = sum(self.weight[w] for w in x), sum(self.weight[w] for w in y)
        shared, free = 0.0, list(y)
        for w in x:
            best = max(free, key=lambda v: similar(w, v), default=None)
            if best and (best == w or (len(w) > 4 and not w.isdigit() and similar(w, best) >= 0.92)):
                shared += min(self.weight[w], self.weight[best])
                free.remove(best)
        return shared / max(min(wx, wy), 0.01), shared / max(wx + wy - shared, 0.01)

    def compare(self, a: Record, b: Record) -> Answer:
        r, x, y = self.rule, a.address, b.address
        pa, pb = local_phone(a.values.get("phone", "")), local_phone(b.values.get("phone", ""))
        phone_same = bool(pa) and pa == pb
        phone_differs = bool(pa and pb) and pa != pb
        part, whole = self.names(a, b)
        street = same_street(x, y, r["street_typo"])
        phone = "same phone" if phone_same else "different phones" if phone_differs else "phone missing on one side"
        detail = f"names {part:.0%} alike, {phone}"

        if street and same_number(x, y):
            if part >= r["name_same"]:
                return Answer(SAME, "same address, same name", detail, 3 + part + phone_same)
            if phone_same and part >= r["name_unlike"]:
                return Answer(SAME, "same address, same phone, names overlap", detail, 3 + part)
            if phone_same:
                return Answer(ASK, "same address and phone, but different names", detail, 1.5)
            if part >= r["name_unlike"]:
                return Answer(ASK, "same address, names only partly alike", detail, 1 + part)
            if not phone_differs:
                return Answer(ASK, "same address, different names, no phone to settle it", detail, 1)
            return Answer(DIFFERENT, "same address, but name and phone both differ", detail)

        slip = street and number_slip(x.number, y.number)
        # A head-office number printed against many addresses says nothing about any one of them.
        phone_same = phone_same and pa not in self.switchboard
        if whole >= r["name_strict"]:
            # Within one list, two entries one digit apart are more likely two sites than a typo.
            if slip and phone_same and a.source != b.source:
                return Answer(SAME, "house number slip: name, street and phone all agree", detail, 2.5)
            if phone_same or slip:
                return Answer(ASK, "same name, different address: moved, or two sites?", detail, 1)
        elif street and phone_same and part >= r["name_same"]:
            return Answer(ASK, "same name, phone and street, different house number", detail, 1)
        elif phone_same and part >= r["name_unlike"] and (slip or same_number(x, y)):
            return Answer(ASK, "same phone and house number, but the street differs" if not street
                          else "same phone, house number one digit apart, names overlap", detail, 1)
        return Answer(DIFFERENT)


def candidates(records: list[Record]) -> set[tuple[int, int]]:
    """Pairs worth comparing: they share a house number, a phone, or a street and a distinctive word."""
    bins = defaultdict(list)
    for i, r in enumerate(records):
        a = r.address
        bins["number", a.number].append(i)
        if a.number_to:
            for n in range(int(a.number) + 2, int(a.number_to) + 1, 2):
                if n - int(a.number) <= 60:
                    bins["number", str(n)].append(i)
        if r.values.get("phone"):
            bins["phone", local_phone(r.values["phone"])].append(i)
        for w in name_words(r.values["name"]):
            bins["street", a.street.replace(" ", "")[:4], w].append(i)
    return {(i, j) for ids in bins.values() for x, i in enumerate(ids) for j in ids[x + 1:] if i != j}


# ---------- grouping ----------

@dataclass
class Link:
    a: str
    b: str
    answer: Answer


@dataclass
class Groups:
    groups: list[list[Record]]
    links: list[Link]             # why each group holds together
    questions: list[Link]         # pairs a person must settle


def group(records: list[Record], rules: dict, decisions: dict | None = None) -> Groups:
    """Join the strongest pairs first. Refuse a join that would put two records marked different together."""
    decisions = decisions or {}
    matcher = Matcher(records, rules)
    answers: dict[tuple[str, str], Answer] = {}
    for i, j in candidates(records):
        a, b = sorted((records[i], records[j]), key=lambda r: r.key)
        answers[a.key, b.key] = matcher.compare(a, b)
    by_key = {r.key: r for r in records}
    for (a, b), (verdict, who) in decisions.items():
        if a in by_key and b in by_key:
            answers[a, b] = Answer(verdict, f"decided by {who}", "", 9)
    kept_apart = {pair for pair, (verdict, _) in decisions.items() if verdict == DIFFERENT}

    home = {r.key: r.key for r in records}
    members = {r.key: [r.key] for r in records}
    links, questions = [], []

    def clash(x: str, y: str) -> str:
        """A reason two whole groups cannot be one customer, even though one pair of records matched."""
        for p in members[x]:
            for q in members[y]:
                pair = (min(p, q), max(p, q))
                if pair in kept_apart:
                    return "a person said two of these are different"
                answer = answers.get(pair)
                if answer and answer.verdict == DIFFERENT and answer.rule:
                    return answer.rule
                one, two = by_key[p], by_key[q]
                if answer and answer.verdict == ASK and one.source == two.source and not same_number(one.address, two.address):
                    return "one list shows these as two entries at two addresses"
        return ""

    for (a, b), answer in sorted(answers.items(), key=lambda kv: (-kv[1].strength, kv[0])):
        if answer.verdict != SAME:
            continue
        x, y = home[a], home[b]
        if x == y:
            continue
        why = "" if answer.strength == 9 else clash(x, y)
        if why:
            questions.append(Link(a, b, Answer(ASK, f"matches one record but not the rest: {why}", answer.detail, 1)))
            continue
        links.append(Link(a, b, answer))
        for key in members[y]:
            home[key] = x
        members[x] += members.pop(y)
    settled = {(min(home[a], home[b]), max(home[a], home[b])) for a, b in kept_apart if a in home and b in home}
    asked = {}
    for (a, b), answer in sorted(answers.items(), key=lambda kv: (-kv[1].strength, kv[0])):
        if answer.verdict == ASK and home[a] != home[b]:
            asked.setdefault((min(home[a], home[b]), max(home[a], home[b])), Link(a, b, answer))
    for q in questions:
        if home[q.a] != home[q.b]:
            asked.setdefault((min(home[q.a], home[q.b]), max(home[q.a], home[q.b])), q)
    questions = [q for pair, q in asked.items() if pair not in settled]
    groups = [[by_key[k] for k in sorted(keys)] for keys in members.values()]
    return Groups(sorted(groups, key=lambda g: g[0].key), links, questions)
