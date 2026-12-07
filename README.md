# Bellhaven ownership sync

Keeps the CRM's picture of which facilities Bellhaven Senior Living owns in step with Bellhaven's website.
It runs daily, **proposes** changes with evidence, and writes to the CRM **only when a reviewer approves**.

**Time spent:** 2-3 hours, built with Claude Code as a coding assistant.

```
scraper.py   website  -> 35 locations (name, street, city, state, zip, care offerings, phone)
crm.py       CRM API  -> all accounts
matcher.py   locations x accounts -> proposals (pure function, unit-tested)
store.py     SQLite: runs + proposals + decisions (what makes re-runs safe)
pipeline.py  the daily job: scrape -> read CRM -> match -> queue. Never writes to the CRM.
app.py       local review app: evidence, CRM-now vs proposed diff, Approve / Reject
applier.py   executes an approved proposal (with a staleness check first)
```

## Run it

```bash
pip install -r requirements.txt
export BH_API_TOKEN=<your token>
python pipeline.py          # queue proposals
python app.py               # http://localhost:5050
pytest -q
```

Schedule: `.github/workflows/daily-sync.yml` (11:00 UTC daily, state persisted on a `sync-state` branch) or `crontab.txt`.

## How matching works

**Scraping.** The `/communities` directory lists 34 communities, but the homepage says 35. The 35th, *Bellhaven Meadows of Findlay*,
is a new acquisition linked only from a homepage banner. So the scraper follows the pager *and* collects every
`/communities/<slug>` link on the home and about pages. It follows the "Next" link rather than counting pages, because an
out-of-range `?page=` silently returns the last page.

**Normalisation.** Street addresses collapse suffixes and directions (`Road West` = `Rd W`, `Pk` = `Pike`, `Northwest` = `NW`).
Names expand abbreviations and drop filler words (`Rehab and` = `Rehabilitation &`, `Centre` = `Center`, `Healthcare` = `Health Care`).

**A CRM account matches a location if**
- the normalised street matches in the same state and the city or ZIP agrees, **or**
- the name is at least 90% similar **and** the city/state is the same.

So a renamed facility still matches on its address (Riverbend Manor -> Bellhaven of Chagrin Falls). A bad address still matches on
its name and city (Ashtabula's CRM street is a PO Box). The same name in another state does *not* match (Amberly Manor, Colorado Springs).

Only "live" accounts are candidates: not parent accounts, not Inactive, and not already retired by `duplicate_of_account` or
`chow_current_account`. That rule is what makes approved outcomes stick on the next run.

**When several CRM records match one location**, one survives and the rest are proposed as duplicates. The survivor is chosen in this order:
1. already under Bellhaven
2. has billing history
3. phone matches the website
4. closest name
5. lowest id, so the choice is deterministic

## Outcomes (first run on my CRM copy)

| Kind | # | What approval does | Examples |
|---|---|---|---|
| Confident match | 16 | nothing (shown for audit) | Maplewood, Akron, Goshen… |
| Field fix | 9 | PATCH name / street / zip + note | Riverbend Manor -> Bellhaven of Chagrin Falls; Sunny Acres -> Bellhaven Willow Creek; Chesterton Senior Commons -> Bellhaven of Chesterton; Portsmouth zip 45626 -> 45662; Ashtabula PO Box -> 3156 W Prospect Rd; 4 formatting-only renames |
| Re-parent | 4 | PATCH parent_id (+ rename) + note | Crossings of Lima (Harborview, rev but $0 AR); Cedar Trail of Zanesville -> Bellhaven of Zanesville; Kettering Care Centre -> Bellhaven of Kettering; Bellhaven Meadows of Findlay (no parent, $0 AR) |
| CHOW | 3 | see SOP below | Tiffin, Marietta (Cedar Trail, rev + AR); Sandusky (sold to Millstone) |
| Duplicate | 7 | `duplicate_of_account` = survivor, status Inactive, note | Harborview copies of Port Clinton & Erie; Cedar Trail + Harborview copies of Monroe; 2 extra Kettering records; second Owosso record |
| New account | 4 | POST under Bellhaven | Batavia, Carlisle PA, Amberly Manor (Hudson OH), Bellhaven at Union Square |
| Not on website | 2 | status Needs Review + note | Bellhaven Care Center of Alliance, Bellhaven of Coldwater |

**Final state:** 28 of the 29 proposals were approved and applied; none failed or went stale. I rejected one, the Ashland rename
("Health Care Center" -> "Healthcare Centre"): it is the same facility and only the spelling differs, so I left the CRM name alone.
A later run finds 34 matches and 0 new proposals, and does not re-propose Ashland.

### The CHOW SOP
Before moving any account to another parent, the matcher checks `lifetime_revenue > 0 AND outstanding_ar > 0`.
- **Both true** (Tiffin $84k / $12.4k, Marietta $51k / $3.8k): the old account is left exactly as it is. A new account is created
  under Bellhaven from the website data. The old account gets `chow_current_account = <new id>`. That PATCH is the only change to the old record,
  so no note and no status change. It is one proposal, so the create and the pointer are approved together.
- **Otherwise** (Lima has revenue but $0 AR; Zanesville, Kettering and Findlay have none): the existing account is re-parented.
- **Sandusky is the sale in the other direction.** It is under Bellhaven but no longer on the website. *Millstone Care of Sandusky*, under
  Millstone Health Partners, sits at the same address, and Sandusky has $130k revenue and $5.2k AR. So the old account is kept as is, and
  its `chow_current_account` points to the Millstone account that already exists. No new account is needed.
- The revenue and AR values are stored as **preconditions**. If billing changes between proposal and approval, the approval is refused as
  *stale*, because the SOP decision might no longer be right.

### Judgment calls
- **Not on website -> Needs Review, not Inactive and no parent change.** Missing from a marketing site is weak evidence: it could be a
  sale, a closure or a website omission. We also don't know the new owner. A human should decide.
- **Union Square.** *Union Square Senior Living* (Juniper Point, 240 Market St, New Albany) has a similar name in the same city,
  but the street is different and Juniper Point is not a Bellhaven acquisition. I treat it as a different facility and create a new
  account. The rejected candidate is shown in the evidence, and the proposal is marked medium confidence.
- **Kettering** has three records at 3313 Wilmington Pike, all with no billing history. The survivor (Kettering Care Centre, the Harborview
  record) comes from the deterministic tie-break. Picking any one of them is fine, as long as only one survives.
- **Formatting-only renames** (Grove City, Arbors - Dayton, Ashland, Sycamore Ridge) are proposed at medium confidence. Setting the name
  to the operator's own published name makes the CRM searchable by what reps see on the site.
- **What is not touched:** phone numbers differ on many records, but phone is not one of the scraped fields in scope, so it is only used
  as matching evidence and for new accounts. Street formatting differences (`Lane` vs `Ln`) are not proposed, to keep the queue free of noise.

## Re-run safety
- Each proposal's key is a hash of its kind and its exact actions, with the dated note left out.
- Approved or rejected keys are never queued again.
- Approved changes also stop matching naturally. Retired accounts are no longer candidates, and new or re-parented accounts now match as confident.
- A pending proposal that a later run no longer produces is marked *superseded*, so it can't be approved against an outdated CRM.
- If a scrape returns fewer than 10 locations, the run aborts. A broken scrape can't then flag the whole portfolio as "not on website".
- Verified: a second run queues 0 new proposals.

## How I used AI tools
I built this with Claude Code (Anthropic's coding agent), and it wrote most of the code. My part was directing it, checking its work, and
making the review decisions.

- **Exploring.** I had it probe the site and the API first. That is how the two scraper traps surfaced (the 35th community linked only
  from the homepage, and `?page=4` silently repeating page 3) before any matching code existed.
- **Building.** It wrote the scraper, matcher, store, review app and applier. I had it keep the matcher a pure function with unit tests,
  so the rules can be changed and re-checked without touching the live CRM.
- **Verifying, not trusting.** Before approving in bulk I tested one of each risky write against the live CRM and checked the result in
  the CRM browser: a field fix (Portsmouth ZIP), a new account (Batavia), and a CHOW (Tiffin). After the last approval I had it
  independently compare all 35 locations against the CRM through the API, separately from the pipeline's own logic.
- **Understanding.** I had it walk me through each module and the SOP reasoning until I could explain every proposal myself. Every
  approve and reject was my own click in the review app; the AI never approved anything.

Where it needed correcting: it first used Flask decorators my installed version doesn't support, and an early draft of the explainer
overstated two numbers, which I caught by checking them against the real run.

## What I'd do next
Use Postgres instead of SQLite so the job and the app share state. Add reviewer identity on decisions. Add an "edit before approve" option,
for example to choose a different duplicate survivor. Send a Slack digest of new proposals. Use a geocoder for address matching, in place of suffix tables.
