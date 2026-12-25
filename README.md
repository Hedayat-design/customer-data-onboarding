# Customer data onboarding

"We have nine lists of customers. Get them into the CRM without making a mess."

This takes 3,337 messy rows, fixes the formats, finds the duplicates, checks the required fields, and shows exactly what would
change in the CRM. Nothing is loaded until a person approves that exact plan.

![The report: 2,597 rows ready, 740 held back](docs/report.jpg)

| 3,337 rows became | Customers | Rows |
|---|---|---|
| Ready to load | 888 | 2,597 |
| Held until a person answers a question or fills a gap | 353 | 736 |
| Unusable: no readable street address | – | 4 |

The data is real: nine public lists of Chicago childcare providers, published as a
[record-linkage example by dedupe.io](https://github.com/dedupeio/dedupe-examples). The CRM is a local SQLite file standing in for a
real one.

## Try it

Needs Python 3.11 or later and nothing else.

```powershell
python -m onboard fetch                     # download the lists (pinned and checked)
python -m onboard run                       # writes out/report.html and the plan; loads nothing
python -m onboard approve --by "Your name"
python -m onboard load
python -m onboard undo                      # take the last load back
python -m onboard evaluate                  # score the matching
```

To see updates as well as new customers, load the older lists first, then everything:
`python -m onboard run --lists "DFSS 2011,Ounce 2011"`, approve, load, then a plain `run`.

## What was wrong with the lists

- **Columns had slid.** Someone pasted nine lists into one sheet, and in 1,038 rows everything after the phone number landed two
  columns to the right, so emails sat under "Purple binder service type". In one list 385 rows had slid and 3 had not. Each *row* is
  checked against the known layouts, and a row that fits none is held back.
- **Area codes were gone.** 886 of the 888 phone numbers ready to load have seven digits. Chicago has several area codes, so none was
  filled in. Set `full_phone = true` in `config/rules.toml` to hold these back too.
- **Zips were missing** from one whole list of 1,328 rows. Another list usually has it. If not, the customer is held, sometimes with a
  suggested zip from the neighbours either side.
- Text was garbled by being saved in the wrong encoding twice, and addresses were written in every possible way.

## How it decides what is a duplicate

A customer is **one provider at one place**. The rules are plain code in [onboard/match.py](onboard/match.py), with no AI model, and every merge
names its rule.

| Evidence | Result |
|---|---|
| Same address, same name | Merge |
| Same address and phone, names overlap | Merge |
| Name, street and phone agree, house number one digit off, in two different lists | Merge |
| Same name and phone, different address | Ask: moved, or two sites? |
| Same address and phone, different name | Ask: renamed or taken over? |
| Same address, name and phone both differ | Keep apart |

If a record matches two customers that clash with each other, it does not glue them together. It becomes a question. The report has
Same / Different buttons for the 114 questions and saves the answers as a file the next run reads.

## How good is the matching?

The dataset comes with an answer key. The rules were tuned on half of it, and the other half was scored once with the rules frozen.

| Held-out half, 1,733 rows | Merges the key agrees with | Duplicate pairs found | Found, or sent to a person |
|---|---|---|---|
| Exact match (a spreadsheet's "remove duplicates") | 100% | 21.6% | 21.6% |
| Same cleaned address, nothing else | 98.4% | 95.0% | 95.0% |
| This matcher | 98.8% | 91.9% | 97.6% |

**The key is not the truth, so read those numbers with care.** Most of its ids are just the house number plus the zip, which is why matching on
address alone scores so well. It gives one id to two schools, Chavez at 4747 S Marshfield and Hamline at 4747 S Bishop, because both are number 4747.

So every held-out disagreement was read, after the changes below. Of 52:

- **34** are mistakes in the key.
- **10** are two providers sharing a building, which the key counts as one customer and this does not.
- **7** are real misses, all about two customers.
- **1** is unclear.

They are listed in [docs/held-out-disagreements.csv](docs/held-out-disagreements.csv). Claude did this reading, not a person who knows these providers.

Two more things to know:

- Reading the misses led to three small changes that ask more questions. The held-out half now scores 99.0%, 91.9% and 97.9%, but it is no
  longer unseen.
- Agreeing with the key proves little when both lean on the address. The 45 weakest merges were read too: 41 are clearly the same place, and 4 join separately named
  programs with one building and one phone, such as Doolittle East and Doolittle West.

The suggested zips were tested by hiding known ones: 37 of 38 were right. That is why they are suggestions.

## What protects the CRM

- **Every row is counted.** If a row is missing or counted twice, the run stops.
- **The approval covers one plan.** Change the plan, or the CRM, and it is refused.
- **Loading twice does nothing.** Each row remembers which customer it became.
- **People's edits win.** If someone changed a value in the CRM, it is left alone and listed.
- **New lists are checked against customers already in the CRM**, not just against each other.
- **A load happens completely or not at all**, and `undo` takes back the last one unless someone has edited it since.

These rules were each broken on purpose to confirm that a test fails.

## What it does not do

- It has not been connected to a real CRM such as HubSpot or Salesforce. `out/customers_ready.csv` is the file to import.
- It has not been tried on another company's data. New lists need an entry in `config/sources.toml`, and the address rules know US, mostly
  Chicago, addresses.
- The 114 questions are unanswered. Nobody has reviewed them yet.
- The lists date from about 2011 to 2012, so do not use them to contact anyone.

**Privacy:** the lists name real people, some running childcare from home. The data, the reports and the CRM file stay on your machine
and are ignored by git.
