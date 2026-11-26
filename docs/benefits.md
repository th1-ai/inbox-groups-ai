# The business case

## The promise

- **Why:** Group quotes take a salesperson an hour of spreadsheets, and the group usually asks
  three hotels at once. The first clear answer often wins.
- **Output:** A priced group quote, rooms and F&B, ready for approval the same day the request lands.

## What it changes

A request lands, the agent reads the dates, rooms and meals, applies your own group pricing,
floors, contract rates and terms, and leaves a complete draft. The salesperson checks the
numbers and the wording instead of building the quote from a blank sheet. The formula behind
every price is one line in the item events, so the check is fast.

## What to measure

`make report` reads your own database. Track:

| Measure | In the report | Why |
|---|---|---|
| Group requests answered the same day | median email-to-draft time, and your own send times | the measure the promise is about |
| Quotes drafted | "Quotes drafted" | volume the agent carried |
| Edited before approval | edit rate | how far the rules and wording are from what your team would write |
| Waiting on a person | `needs_human` | how often a block is large, a night is tight, or a price is asked for |
| Quote outcomes | `python3 tools/review.py quotes` | replied, accepted, declined |

Record, before you start, how long a group quote takes today and how many requests are
answered the same day. The report counts what the agent did; it does not estimate revenue.

## Honest caveats

- The quote is only as good as `knowledge/group-pricing.yaml`, the PMS rates export and
  `contracts.csv`. A stale `rates.csv` gives stale prices.
- Displacement is a proxy (share of the rooms left on a night), not a forecast.
- The agent never holds rooms. A group can still go elsewhere while your team reads the draft;
  speed depends on how quickly the draft is approved.
- Group requests in a language outside `hotel.languages` always go to a person.
- Illustrative figures from other hotels do not predict yours. Measure your own.
