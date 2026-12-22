# Reconnaissance: what the LIS data actually looks like

Checked on 2026-12-13/14 (US Eastern) against the live LIS files. Every number below comes from a
script in `scripts/recon/` and a file in `docs/recon/`; rerun them to refresh.

| Script | Output in `docs/recon/` | Feeds |
|---|---|---|
| `probe_availability.py`, `probe_followup.py` | `availability.csv` | Availability |
| `wayback_check.py` | `wayback_csv_sessions.csv`, `legacy_host_check.csv` | Sources, Availability |
| `download_raw.py` | (raw files in gitignored `data/raw/`) | everything below |
| `profile_files.py`, `schema_matrix.py` | `schemas/`, `profile_summary.csv`, `schema_matrix.md` | Schema matrix, Data quality |
| `action_vocab.py` | `action_strings.csv`, `action_coverage_by_session.csv`, `action_unmatched_top50.csv`, `action_event_counts.csv` | Action vocabulary |
| `base_rates.py` | `base_rates.csv`, `label_mismatches.csv` | Base rates |
| `special_cases.py` | `checks.json` | Freshness, Special cases, Timestamp classification, Identity |
| `fetch_calendars.py`, `parse_calendars.py` | `calendar_days.csv`, `calendar_notes.csv` | Calendar |
| `legiscan_profile.py` (Phase 1) | `legiscan_profile.json` | LegiScan |

| Question | Short answer |
|---|---|
| Which sessions exist as LIS CSV files? | **2023, 2024, 2024 Sp. I, 2025, 2026, 2026 Sp. I, 2027** (plus a fragment of 2022). Nothing before 2022 on either host. |
| Can we train on 2016 onward from LIS? | **No.** See [Availability](#availability) and the D-05 proposal. |
| Is the 2027 History file live? | **No.** Every blob History file stopped updating at the end of July 2026; 2027 History holds no 2027 actions. |
| Do the action strings map cleanly? | Yes: 140 patterns match **99.94%** of 290,104 History rows, and at least 99.9% in every session. |
| Do our base rates match VPAP? | Yes where data exists: 2023 43.0% vs 43%, 2024 45.8% vs 46%, 2026 House bills 47.5% vs ~47%. |
| Are any 2026 carryovers still alive? | **No.** All 443 bills carried into 2027 (429 of them HB/SB) were left in committee on 2026-11-17. |

## Contents
1. [Sources and terms](#sources-and-terms)
2. [Availability](#availability)
3. [Schema matrix](#schema-matrix)
4. [Data quality](#data-quality)
5. [Action vocabulary and coverage](#action-vocabulary-and-coverage)
6. [Special cases (with examples)](#special-cases-with-examples)
7. [Timestamp classification](#timestamp-classification)
8. [Base-rate sanity check](#base-rate-sanity-check)
9. [Calendar and politics](#calendar-and-politics)
10. [Identity crosswalks](#identity-crosswalks)
11. [LegiScan](#legiscan)
12. [Risks and recommended changes to Phases 1-3](#risks-and-recommended-changes-to-phases-1-3)

---

## Sources and terms

| Source | URL | What we used it for |
|---|---|---|
| New LIS CSV files (Azure blob) | `https://lis.blob.core.windows.net/lisfiles/{year}{type}/{FILE}` | 2024 onward; the production source |
| Legacy LIS CSV files | `https://legacylis.virginia.gov/SiteInformation/csv/{yy}{type}/{File}.csv` | 2022-2024 (the only years still served) |
| LIS data-file terms | https://help.lis.virginia.gov/data/index.asp, https://lis.virginia.gov/data-files | Terms below |
| DLS session calendars | `https://dls.virginia.gov/pubs/calendar/cal{YYYY}_2.pdf` | Session dates 2006-2026 (no 2027 PDF yet) |
| Internet Archive CDX index | `web.archive.org/cdx/search/cdx` (metadata query only) | Checked whether older legacy CSVs were archived: only 2023 and 2024 were (`wayback_csv_sessions.csv`) |
| LegiScan datasets | `https://api.legiscan.com/` (`getDatasetList`, `getDataset`; key in the query string, always redacted) | 2016-2024 history (D-05 Option B), 2023-2024 overlap check, member party for every session (D-25). See [LegiScan](#legiscan) |

**Terms, as published on the LIS help page (read 2026-12-14):**
- Approved: download and keep copies "for historical research, indexing, and updates"; turn the data into a public, searchable database of factual legislative information.
- Requested: attribution with direct links to lis.virginia.gov; limit download frequency (all files hourly during session, History nightly).
- Not approved: redistributing the original CSV files.
- The LIS API is for personal use only. It was not called.

**How we fetched:** HEAD requests for the availability probe, then GETs for 136 files (about 76 MB),
all with the User-Agent `BillOdds-Research/0.1 (+contact: placeholder-pending-owner)` and at least
1.1 s between requests to each host (`scripts/recon/common.py`). Raw files sit in the gitignored
`data/raw/`, with ETag and Last-Modified in `data/raw/_manifest.json` so later runs can send conditional GETs.

## Availability

Full matrix: `docs/recon/availability.csv` (2,211 probes: source, session, file, spelling, HTTP
status, size, Last-Modified, ETag, Content-MD5).

**The documented legacy path on `lis.virginia.gov`** (`/SiteInformation/csv/241/History.csv`) answers **301**, redirecting to a help page (`legacy_host_check.csv`), so only `legacylis.virginia.gov` was probed in bulk.

**Probed:** blob 2016-2027 × types 1-3 × 15 files, in four spellings where a session existed; blob
2016-2023 again in Title.csv spelling; legacy `yy1`-`yy3` for 1994-2024 × 17 files (for 1994-2005
`Bills.csv` first, expanding only on a hit).

### What exists

| Session | Blob (new LIS) | Legacy host | Notes |
|---|---|---|---|
| 1994-2021, all types | 404 | 404 | Nothing. The Internet Archive has no copies before 2023 either. |
| 20221 (2022 regular) | 404 | 17 files, but only **363 bills** | This is the 2022 **Special Session I** file. It holds the 47 regular-session HB/SB continued into the special session ("pursuant to HJR455"; see [Special cases](#special-cases-with-examples)), the new 6000-series bills, and resolutions. Not usable as the 2022 regular session. |
| 20231 | 404 | 17 files, 3,029 bills | Complete; includes the 156 bills carried over from 2022 |
| 20241 | 9 files | 17 files, 3,595 bills | Both hosts. Use legacy (see [Data quality](#data-quality)). |
| 20242 (2024 Sp. I) | 12 files | 15 files (no subject index) | Budget special session |
| 20251 | 14 files | 404 | |
| 20261 | 14 files | 404 | |
| 20262 (2026 Sp. I) | 11 files | 404 | Budget (HB30) plus 4 SBs |
| 20271 | 10 files | 404 | 496 bills (443 carried over from 2026, 429 of them HB/SB) |
| 20263, 20243, … | 404 | 404 | |

### File-name spelling on the blob

Blob names are case-sensitive, and the spelling **differs by file**. The help page's example (`BILLS.CSV`) holds only for some of them:

| Spelling that works | Files |
|---|---|
| `UPPER.CSV` | BILLS, HISTORY, VOTE, DOCKET, SUBDOCKET |
| `Title.csv` | Amendments, CommitteeMembers, Committees, FiscalImpactStatements, Members, Sponsors, SubCommitteeMembers, Summaries, VoteStatements |
| none tried | **Section**: absent in every blob session (tried Section/SECTION/Sections/BillSection(s) with .csv/.CSV) |

Some blob files are missing per session: 20241 lacks Amendments, CommitteeMembers, Docket,
SubCommitteeMembers and Subdocket. 20271 lacks Docket, Subdocket, FiscalImpactStatements and
VoteStatements, presumably until session starts.

### Freshness (Last-Modified on 2026-12-14)

| Session | Most blob files | HISTORY.CSV | Latest date inside History | Latest last-action date in Bills.csv |
|---|---|---|---|---|
| 20251 | 2026-12-11 | **2025-11-20** | 2025-05-31 | 2026-12-09 |
| 20261 | 2026-12-14 (hourly) | **2026-07-29** | 2026-06-29 | 2026-11-17 |
| 20262 | 2026-12-14 | **2026-07-30** | 2026-07-01 | 2026-10-30 |
| 20271 | 2026-12-14 (hourly) | **2026-07-30** | **2026-03-11** | 2026-12-10 |

The documented "nightly" History has not been regenerated for any session since **2026-07-30**.
Bills.csv and the other files are current. For 2027 this means:
- **No 2027 History events exist.** The 4,973 History rows in 20271 are copies of the 2026 histories of the carried-over bills (identical, row for row, to 20261).
- 53 bills in 20271 (47 of them HB/SB) have no History at all, and the fall carryover actions (2026-11-17) appear only in the `Last_*_action` fields of Bills.csv.
- 445 bills in 20261 have a Bills.csv last action later than the newest History row.

Whether History resumes when session starts on 2027-01-13 is unknown. This is the largest operational risk (see [Risks](#risks-and-recommended-changes-to-phases-1-3)).

## Schema matrix

Generated by `scripts/recon/schema_matrix.py` (`docs/recon/schema_matrix.md`); one JSON profile per
file per era in `docs/recon/schemas/<era>/<file>.json` (header variants, per-session row counts,
encodings, null rates, key checks, date formats, five example rows). Per-session summary:
`docs/recon/profile_summary.csv`.

| File | Legacy (2022-2024) | New LIS blob (2024-2027) | Differences |
|---|---|---|---|
| Bills | 41 columns as documented | same 41 | same names; **date formats differ** (below) |
| History | Bill_id, History_date, History_description, History_refid | same | legacy History is documented with 3 columns but has **4**; what `History_refid` holds differs (below) |
| Vote | headerless: vote id, then (member id, vote) pairs | same layout; a stray first line (`10458X`) | vote-id format changes |
| VoteStatements | Bill_ID, History_RefID, Vote_Date, Legislator_ID, Recorded_Vote, Vote_Statement | same | |
| Members | MBR_HOU, MBR_MBRNO, MBR_NAME, **MBR_MBRID** | MBR_HOU, MBR_MBRNO, MBR_NAME | dropped `MBR_MBRID` (the legacy short id). **No party column in either era.** |
| Sponsors | MEMBER_NAME, MEMBER_ID, BILL_NUMBER, PATRON_TYPE | same | `PATRON_TYPE` = `1 - Chief Patron`, `2 - Chief Co-Patron`, `n - Co-Patron` (legacy special sessions use `1001 - …`) |
| Committees | CHAMBER, COM_NAME, COM_COMNO | same | names padded with spaces |
| CommitteeMembers | CMB_COMNO, CMB_MBRNO | same | |
| SubCommitteeMembers | CHAMBER, **COMMITTE_NUMBER**, SUBCOMMITTEE_NUMBER, MEMBER_NUMBER | …, **COMMITTEE_NUMBER**, … | renamed (spelling fix) |
| Docket / Subdocket | Com_no, Doc_date, Doc_no / Sub_no, Bill_no | same | legacy files are **empty**; blob holds **Senate committees only** |
| FiscalImpactStatements | HST_BILNO, HST_REFID | HST_BILNO, HST_REFID, **HST_URL** | added the PDF URL; header quoting defect |
| Summaries | SUM_BILNO, SUMMARY_DOCID, SUMMARY_TYPE, SUMMARY_TEXT | same | type labels change (`Introduced` vs `SUMMARY AS INTRODUCED`); text is HTML |
| Amendments | BILL_NUMBER, TXT_DOCID | same | space-padded ids only, no dates |
| Section | Bill_Number, CodeSection, Subjects | **absent** | Code sections changed: legacy only |
| CiBillSubjects / CiParentChildSubjects | subject index | **absent** | legacy only (2022-2024) |

**Date formats.** Legacy files use `MM/DD/YY`. Blob 2024 uses ISO datetimes (`2024-02-13T00:00:00`).
Blob 2025 onward uses `M/D/YYYY` without zero padding. VoteStatements uses ISO with time of day
(`2026-02-05T08:44:37`), the only place a time of day appears.

**Identifier formats.**
- Member ids: legacy Bills `Patron_id` is `H173`, while every new-era file and legacy Sponsors and Members use `H0173`.
- Bill numbers: Summaries and legacy FIS zero-pad (`HB0001`); Amendments space-pads (`HB1003␠␠␠␠␠`).
- Vote ids: legacy `H14V0011` / `HV1148`; new `26110262` (House floor), `SV901` (Senate floor), `H14V2610034` (committee), `H14002V2610208` (subcommittee).

## Data quality

| Issue | Where | Consequence |
|---|---|---|
| Encoding | Legacy Bills.csv is **cp1252** (e.g. `\xae`, `\xf1` in titles); every other file in both eras is UTF-8 with a BOM | decode with utf-8-sig, fall back to cp1252, per file |
| Unescaped quotes inside quoted fields | blob 20241 Summaries (`class="sumtext"`): **2,733 of 6,235 rows** parse to the wrong width; blob 20241 Bills: 2 rows; every Sponsors row in both eras (`"1" - Chief Patron`; legacy `"1001" - Chief Patron`; the legacy case was found in Phase 1, hidden in Phase 0 by a lenient reader) | needs a tolerant parser plus row-count checks; strict DuckDB `read_csv` will reject or misalign rows |
| Header quoting | blob FiscalImpactStatements header `"HST_BILNO", "HST_REFID"` and blob 20241 History header `Bill_id,History_date, "History_description", "History_refid"` (a space before each quote, so the quotes become part of the name) | strip quotes and spaces from header names; a reader that does not will find no description column (`tests/test_recon_helpers.py` covers this) |
| Embedded newlines | Summaries (HTML with `\r\n`), VoteStatements | must be read as quoted multi-line fields |
| Error text in data | legacy VoteStatements: in **every row** of 20231 (8) and 20241 (118), `Legislator_ID` and `Recorded_Vote` hold SQL Server error text, not a member id and a vote (found in Phase 1). Phase 0 saw the same error text in the `Legislator_ID` column of 20242, which is not ingested. `Vote_Statement` is intact | the contract declares the two columns corrupt; Phase 2 takes member and vote from `Vote_Statement` |
| Description split across two rows | legacy: long "Approved by Governor-Chapter n (effective on the 1st day of the 4th month following the month" continues on the next row (`G of adjournment of the 2022 Special Session l)`) | merge continuation rows (seed event `continuation_line`) |
| Typo in deadline text | 24 History rows in 2025 say "March 24, **2024**" | never parse dates out of description text when a structured date exists |
| Same session, two copies | 2024 is served by both hosts. The blob copy is a **migrated re-export**: History stops 2024-05-17 (legacy: 2024-11-07), action wording is rewritten in new-era style for 1,253 bills, and Bills.csv `Passed` disagrees with History on 112 bills | **use the legacy copy for 2024** |
| Missing files | Section and the subject index are absent from the blob; Docket and Subdocket are empty in legacy and Senate-only in the blob | see [Timestamp classification](#timestamp-classification) |
| Keys | Bills: `Bill_id` unique in every file. History: (Bill_id, date, description) repeats in every session except 20262 (e.g. 311 rows in 20261, 177 in legacy 20241), and 263 rows of 20261 are exact full-row duplicates, so there is **no natural key** | key events by (bill, date, file order) and dedupe deliberately |

## Action vocabulary and coverage

`scripts/recon/action_vocab.py` reads History from every downloaded session (290,104 rows; 2024
counted once per host) and normalizes each description:
1. Strip the chamber marker (`H`, `S`, `G`, `C`; new-era governor actions have none).
2. Collapse whitespace.
3. Replace vote tallies with `<VOTE>`, LIS draft ids (`23100645D`, `24107461D-H1`) with `<DOC>`, bill references with `<BILL>`, dates with `<DATE>`, times with `<TIME>`, and remaining digits with `<N>`.

That leaves 3,997 distinct strings (`docs/recon/action_strings.csv`; legacy alone: 2,067).

**Patterns.** `sql/seeds/action_patterns.csv` (v0) holds 140 regexes in priority order, applied to
the normalized string; the first match wins. Columns: `pattern, event_type, chamber_scope,
milestone, terminal_class, is_vote_bearing, notes`. `milestone` is the *candidate* milestone: whether
a committee report is M1 depends on the bill's origin chamber and on it being the first committee,
which the warehouse decides.

| Coverage | Rows | Distinct strings |
|---|---|---|
| All sessions | **289,944 / 290,104 = 99.94%** | 3,869 / 3,997 = 96.8% |
| Worst session | blob 20261: 99.91% | |

Per session: `docs/recon/action_coverage_by_session.csv`. Event counts: `docs/recon/action_event_counts.csv`.
Top 50 unmatched: `docs/recon/action_unmatched_top50.csv`. No unmatched string occurs more than 2 times. They are
procedure on amendments, rulings and vote thresholds ("Ruling of Chair sustained", "Substitute #2 by
Senator X withdrawn", "(Requires 2/3 votes for passage)"), and none of them is terminal. The one
that touches a bill's status is "Subcommittee recommended removing from the table" (2 rows), which
revives a tabled bill rather than ending it.

**How `chamber_scope` is applied** (`match_action` in `scripts/recon/action_vocab.py`; the warehouse
SQL must copy it exactly):
- A scope of `any` or empty applies to every row.
- Otherwise the scope is a set of marker letters (`HS`, `G`, `HSG`), and the row's marker must be one of them.
- A row with **no marker** matches every scope. New-era governor actions have no marker, so a stricter rule would leave every new-era "Approved by Governor-Chapter n" unmatched and break the enactment label.
- Patterns are tried in file order, and the first match wins.

**The two eras word things differently:**

| Legacy (to 2024) | New LIS (2025+) |
|---|---|
| `G Approved by Governor-Chapter 265 (effective 7/1/24)` (2024 HB5) | `Approved by Governor-Chapter 350 (effective 7/1/2026)` (2026 HB1), also `Approved by Governor - Chapter …` (no `G` marker) |
| `S Continued to 2023 in Finance and Appropriations (15-Y 0-N)` | `H Continued to next session in Rules (Voice Vote)` |
| `H Left in Courts of Justice` | `H Left in Committee Courts of Justice` and `H Left in Courts of Justice` |
| `H Impact statement from DPB (HB1)` | `H Fiscal Impact Statement from Department of Planning and Budget (HB1)` |
| `S Finance and Appropriations Committee substitute agreed to` | `S Finance and Appropriations Substitute agreed to` |
| (no equivalent) | `H Placed on Courts of Justice Agenda` (History_refid = agenda id) |
| vote tallies `(12-Y 10-N)` | `(64-Y 34-N 0-A)` or `(Voice Vote)` |

**What `History_refid` holds.** Legacy: a vote id, or blank. New era, any of:
- a vote id;
- the committee id on referrals (`H14`);
- the subcommittee number (`001`);
- the agenda id (`5141`);
- the LIS draft id (`26101997D`);
- the FIS id (`HB1F122`);
- on "Incorporated by" rows, **the surviving bill** (`HB443`).

Join History to Vote.csv only for vote-bearing events. Of the History rows with a tally and a refid, the share whose refid appears in Vote.csv:

| Session | Rows with tally and refid | Found in Vote.csv | Share |
|---|---|---|---|
| 2023 (legacy) | 8,648 | 8,648 | 100% |
| 2024 (legacy) | 10,033 | 10,033 | 100% |
| 2024 (blob copy) | 10,124 | 10,032 | 99.1% |
| 2025 | 9,408 | 8,789 | **93.4%** |
| 2026 | 11,374 | 11,332 | 99.6% |

The 2025 gap (619 votes) means some roll calls cannot be recovered from Vote.csv for that session. Vote features must allow a missing roll call.

## Special cases (with examples)

**Carryovers (2026 → 2027).**
- **Numbers:** they keep their bill number (HB9 is HB9 in both 20261 and 20271), and `Carried_over = Y` in 20271 Bills.csv.
- **History:** it is copied. Each of the 443 carryovers' (all bill types) 20271 History is an exact prefix of its 20261 History, ending with the "Continued to next session" action (HB9: `2/6/2026 H Continued to next session in Rules (Voice Vote)`).
- **Interim committee actions:** they happened, but appear **only in Bills.csv** because History is stale: `HB9 Last_house_action = "Left in Committee Rules", Last_house_action_date = 11/17/2026, Failed = Y`.
- **Counting them.** Four 2026 counts describe the same bills, and they differ for known reasons:

  | Count | What it is |
  |---|---|
  | **443** | all bill types in 20271 with `Carried_over = Y` (429 HB/SB + 14 resolutions) |
  | **429** | HB/SB carried into 2027; also the 2026 HB/SB whose **final** event is "continued" (`base_rates.csv` `h_continued`) |
  | 431 | 2026 HB/SB with `Carried_over = Y` in 20261 Bills.csv (budget bill HB30 excluded): the 429, plus HB496 and SB328, whose flag is stale (below) |
  | 434 | 2026 HB/SB with **any** "continued" event: the 429, plus the four reversed bills below, plus HB30 (continued to the special session) |

  Three of the 429 (HB447, HB919, HB1432) use the wording `Continued pursuant to House Rule 22 to 2027 in …` rather than "Continued to next session"; the seed matches both.
- **Status today:** **all are dead.**

  | Carried into | All bill types | HB/SB | HB/SB with `Failed = Y` | HB/SB latest action |
  |---|---|---|---|---|
  | 2023 (from 2022) | 166 | 156 | 156 | "Left in …" 2022-11-21 (86), 2022-11-22 (70) |
  | 2025 (from 2024) | 405 | 370 | 370 | "Left in …" 2024-11-18 (236), 2024-11-19 (134) |
  | 2027 (from 2026) | 443 | 429 | 429 | "Left in …" 2026-11-17 (429) |

  "Carried into" means introduced before July 1 of the prior year. Among non-HB/SB carryovers, 3 resolutions in 2025 did not fail (one got "Assigned Chapter 600"). A bill a committee wants to move gets reintroduced under a new number.
- **The LegiScan rounds (Phase 2, D-24).** Carried into 2017: 220 HB/SB, 2019: 186, 2021: 365, all counted from the warehouse. Every one was resolved before day 1 except two in 2019: **SB208 and SB944**, both reported from Senate Local Government on 2018-07-24 (5-Y 2-N) during the interim, read on the 2019 floor from 2019-01-09, recommitted on 01-17 and passed by indefinitely on 2019-01-29. So two carryovers survived a fall deadline once in the 2016-2026 record; both still failed. *(Corrected 2026-12-20: the Phase 2 count of 2026-12-18 read their January deaths as fall-deadline deaths.)*
- **Why HB496, HB994, SB328 and SB729 are missing from 2027.** They were continued in 2026 but are not in 20271, because they did not stay continued. The committee took each one up again within days and reported it, and all four were enacted:
  - HB496: continued Feb 6, then `2/13/2026 H Reconsidered by Counties, Cities and Towns`, reported; Chapter 623.
  - SB328: continued Feb 20, then `2/27/2026 H Reconsidered by Counties, Cities and Towns (Voice Vote)`, reported; Chapter 79.
  - HB994: continued Mar 6, reported Mar 9 with no reconsideration row; Chapter 968.
  - SB729: continued Feb 3, reported Feb 12 with no reconsideration row; Chapter 38.

  Bills.csv still shows `Carried_over = Y` for HB496 and SB328, next to `Approved = Y` and a chapter. So neither the first "continued" event nor the `Carried_over` flag is a safe label; see "Reversed terminal events" below.
- **2022 example in legacy:** HB53 was continued on `03/01/22 S Continued to 2023 in Agriculture, Conservation and Natural Resources (15-Y 0-N)`, then `11/21/22 S Left in Agriculture, Conservation and Natural Resources` (with a refid), inside the 20231 file.

**Incorporation.**
- **Legacy, 2023 HB1445:**
  - `01/13/23 H Subcommittee recommends incorporating (HB1380-Campbell, R.R.)`, then `01/23/23 H Incorporated by Courts of Justice (HB1380-Campbell, R.R.)`.
  - The surviving bill records `H Incorporates HB1445 (Scott Wyatt)`.
  - The survivor is named in the parentheses as `<bill>-<patron surname>`. (HB1380 itself was later PBI'd in the Senate, so HB1445's content did not become law; that is the `policy_enacted` case.)
- **New era, 2026 HB46:** `H Incorporated by Courts of Justice (HB443-Hope) (Voice Vote)`, with `History_refid = HB443`.

**Governor actions.**
- **Approval with a chapter:**
  - Legacy, 2024 HB5: `04/02/24 G Approved by Governor-Chapter 265 (effective 7/1/24)`, then `G Acts of Assembly Chapter text (CHAP0265)`.
  - New era, 2026 HB1: `4/8/2026 Approved by Governor-Chapter 350 (effective 7/1/2026)` (no `G` marker), then `Acts of Assembly Chapter text (CHAP0350)`.
  - The chapter number also lives in Bills.csv (`Chapter_id = CHAP0350` for 2026 HB1) and in the `Full_text_docN` list.
- **Veto, sustained:** 2024 HB1, minimum wage. `03/28/24 G Vetoed by Governor`, then `04/17/24 H House sustained Governor's veto`. Override votes are recorded as `Passed in enrolled form rejected (21-Y 19-N)` followed by `Requires 2/3 members present` (2024 SB1).
- **Amendments accepted at the reconvened session:** 2024 HB34.
  - `04/08/24 Governor's recommendation received by House`, then `04/17/24 House concurred … (52-Y 48-N)` and `Senate concurred … (40-Y 0-N)`.
  - Then `G Governor's recommendation adopted`, `Reenrolled`, and `H Enacted, Chapter 800 (effective 7/1/24)`.
  - These bills become law on reenrollment, with no second signature, and the wording is **"Enacted, Chapter n"**, not "Approved by Governor".
- **Amendments partly accepted, then vetoed:** 2026 HB61.
  - `4/22/2026 H Governor's amendment nos. 1 - 3 agreed to`, `Governor's recommendation no. 4 passed by`, and the Senate concurred in nos. 1-3.
  - Then reenrolled and sent back, `Governor's Action Deadline … May 23, 2026`, and `5/19/2026 Vetoed by Governor`.
- **Two veto rounds:**

  | Session | Vetoed before the reconvened session | Vetoed after it | Total in LIS |
  |---|---|---|---|
  | 2023 | 3 | 5 | 8 |
  | 2024 | 153 | 48 | 201 |
  | 2025 | 157 (Mar 24-26) | 38 (May 2) | 195 |
  | 2026 | 8 | 23 | 31 |

  The published 2025 figure of 157 counts only the first round. Some first-round vetoes are dated a day or two after the printed deadline (2025: 142 on Mar 24, 15 on Mar 25-26), so the rounds are split at the reconvened session, not at the deadline.
- **Law without signature:** **no example in 2022-2026.** The pattern is in the seed but untested.

**2021 continuity (20211 → 20212).** **Cannot be checked:** no 2021 files exist on either host. This needs LegiScan (D-05).

**Continuation into a special session.** This is the observable analog of 2021. A regular session can continue bills into a special session by joint resolution. The bill keeps its number and finishes there.

| Regular session | Bills continued to the special session | Wording | Outcome |
|---|---|---|---|
| 2022 | **47**, all HB/SB, including the budget bills HB29 and HB30 | `H Continued to 2022 Sp. Sess. 1 pursuant to HJR455` | All 47 appear in the 2022 Special Session I file (legacy "221") under the same numbers; 20 got chapters there (e.g. HB103 → Chapter 6, HB1046 → Chapter 12) |
| 2024 | 0 | | The 2024 budget was finished in Special Session I as new bills (HB6001, HB6002, SB6001, SB6002) |
| 2026 | **1**: HB30, the 2026-28 budget | `H Continued to 2026 Sp. Sess. 1 pursuant to HJR 316` | HB30 appears in 20262 under the same number with Chapter 1 (Bills.csv shows CHAP0001 in both 20261 and 20262) |

- **Labeling rule:** a bill continued into a special session is not finished. Its outcome is its final state in the special-session file, under the same number.
- **Effect on the 2026 test:** none. The only such bill is HB30, a budget bill outside scope.
- **Effect on training (only if LegiScan adds 2022):** the 47 bills from 2022 would need the special-session file joined in to get their labels right.
- **2026 Special Session I is still open:** 20262 also holds four new bills filed in October 2026 (SB4001-SB4004, e.g. "State fuel taxes; suspension"). They are outside the 2027 scope.

**Reversed terminal events.** A "terminal" action is not always the end. Committees reconsider continuances and kills, and floor defeats are reconsidered. For each bill, `special_cases.py` checks whether a continued or failed event is followed by a later milestone or by enactment:

| Session | Bills with a reversed terminal event | Most common kind | Ended enacted |
|---|---|---|---|
| 2023 | 5 | floor defeat 2, committee defeat 2, PBI 1 | 3 |
| 2024 | 14 | floor defeat 10, continued 4 | 9 |
| 2025 | 6 | floor defeat 4, continued 1, committee defeat 1 | 1 |
| 2026 | 21 | floor defeat 13, continued 4, PBI 2, committee defeat 1, continued to special session 1 | 16 |

**Labeling rule:** a bill's outcome is its **final state** after the last action, never its first terminal-looking event. Phase 2 needs a test bill for each kind (HB496 is a good one).

**"Left in committee".**
- It is an **explicit action** in both eras, recorded with a History_refid but no tally.
- It is dated on or just after the deadline:

  | Deadline | "Left in" actions dated |
  |---|---|
  | crossover 2024-02-13 | 477 on 2024-02-13 |
  | crossover 2026-02-17 | 416 on **2026-02-18** |
  | committee deadline 2023-02-20 | 102 on **2023-02-22** |

- Labels should therefore date the death to the deadline, not to the action date.

**Substitutes, rereferrals, conference reports.**
- **Substitute:**
  - `H Subcommittee recommends reporting with substitute`, `H Reported from … with substitute`, `H Committee substitute printed 22106112D-H1`;
  - then `H Committee substitute agreed to 22106112D-H1` and `H Engrossed by House - committee substitute HB53H1` (2022 HB53).
- **Rereferral:**
  - new era (2026 HB1): `H Reported from Labor and Commerce and referred to Appropriations (15-Y 7-N)` plus `H Referred to Committee on Appropriations`;
  - Senate: `S Reported from Commerce and Labor and rereferred to Finance and Appropriations (8-Y 5-N)` plus `S Rereferred to Finance and Appropriations`.
- **Conference** (2026 HB5): `S Passed Senate with substitute (21-Y 19-N)`, `H Senate substitute rejected by House (3-Y 95-N)`, `S Senate insisted on substitute`, conferees appointed, then `3/13/2026 H Conference report agreed to by House (61-Y 35-N 0-A)` and `S Conference report agreed to by Senate (21-Y 14-N 0-A)`.

**Same-day ordering.**
- History has **no sequence number and no time of day**.
- File order is chronological: in every file, every bill's rows are in non-decreasing date order.
- File order is also stable across regenerations: all 443 carryover histories in 20271 match 20261 row for row, order included.
- Within a day the order is meaningful: report before rereferral before first reading.
- It is not guaranteed across hosts. The blob and legacy copies of 2024 order the same rows differently for 10 bills.
- **Use file order as `event_seq`.**

## Timestamp classification

This drives `model/feature_registry.yaml`. Classes:
- `dated`: each row carries its own date.
- `reconstructable`: a past value can be rebuilt from dated events.
- `static-at-introduction`: fixed when the bill is filed.
- `current-only`: today's value only, so it cannot be a historical feature.

| Data | Row date? | As-of a past date? | Class | Notes |
|---|---|---|---|---|
| History | yes (`History_date`, day only) | yes | `dated` | the event backbone; 2027 freshness unknown |
| Vote / VoteStatements | via History date / `Vote_Date` (with time) | yes | `dated` | |
| Docket, Subdocket | yes (`Doc_date`) | yes, for the dates the file keeps (2025: 2025-01-13…02-17) | `dated` | **Senate only**; House hearings come from History "Placed on … Agenda" (2025+ only) |
| FiscalImpactStatements | no | yes: `HST_REFID` joins to the dated History row "Fiscal Impact Statement from …" (4,313 of 4,317 in 2026; 3,148 of 3,317 in 2025) | `reconstructable` | |
| Summaries | no | yes per version: "as introduced" is fixed at filing; later versions are available from their version date (`Full_text_dateN`, History "Bill text as passed …") | `static-at-introduction` (introduced) / `reconstructable` (later versions) | |
| Sponsors: chief patron | no | yes (also `Bills.Patron_id`) | `static-at-introduction` | |
| Sponsors: co-patrons | no | no: co-patrons can be added or removed during session ("Requests to remove co-patron status" deadline) | `current-only` | becomes `dated` going forward once we archive Sponsors snapshots each hour |
| Section (Code sections) | no | no; reflects the current version | `current-only` | **legacy only (2022-2024)**: absent from the blob, so not available for 2027 |
| CiBillSubjects | no | no; the subject index is assigned by the Cumulative Index, typically after the fact | `current-only` | **legacy only**; not available for 2027 |
| Amendments | no | no: doc ids only (`HB1003AHC1`); the dated facts are History events ("Committee amendments agreed to") | `current-only` | use the History events instead |
| Bills.csv status fields (`Passed`, `Failed`, `Approved`, `Vetoed`, `Carried_over`, `Chapter_id`, `Last_*`) | partly | no | labels only: current-state fields are never features | `Introduction_date` and the `Full_text_docN/dateN` version list are dated |

## Base-rate sanity check

`scripts/recon/base_rates.py` counts HB + SB introduced in the session, excluding budget bills
(title "Budget Bill") and bills carried over in from the previous session (introduced before July 1
of the prior year). It measures each outcome two ways, from Bills.csv flags and from History through
the patterns, and lists bill-level disagreements in `docs/recon/label_mismatches.csv`.

| Session | Introduced HB+SB | Passed both chambers | Share | VPAP | Gap | Enacted (chapter) | Share | Vetoed |
|---|---|---|---|---|---|---|---|---|
| 2021 | n/a | | | 57% | | | | |
| 2022 | n/a | | | 40% | | | | |
| 2023 | 1,904 | 818 | **43.0%** | 43% | 0.0 | 810 | 42.5% | 8 |
| 2024 (legacy) | 2,280 | 1,044 | **45.8%** | 46% | 0.2 | 843 | 37.0% | 201 |
| 2025 | 1,992 | 915 | 45.9% | not given | | 720 | 36.1% | 195 |
| 2026 | 2,362 | 1,155 | 48.9% (House: **47.5%**) | ~47% House | 0.5 | 1,124 | 47.6% | 31 |

- **No gap exceeds 3 points.** 2021 and 2022 cannot be compared, because no data exists (see Availability).
- **2026 vs the political-context figures** ("1,125 of 1,156 passed bills approved"): adding back HB29, the budget caboose that got a chapter, gives exactly 1,156 passed and 1,125 enacted.
- **Labels agree:** in the copies we use, History-derived and Bills.csv outcomes agree on every bill except 3 (`label_mismatches.csv`): 2024 Sp. I HB6004 and 2026 HB275, both enacted with a chapter but with `Passed = N` in Bills.csv, and 2026 SB643, `Passed = Y` in Bills.csv with no "Enrolled" row in History. A fourth, 2023 SB1453, was fixed in the seed: its "Enrolled" row reads `S Enrolleds7210`, an LIS typo. The blob copy of 2024 adds 112 more disagreements, which is why it is not used.
- **Final-state counting:** `h_continued` and `h_incorporated` count a bill only if that is its **last** terminal event (D-27). With that rule, the 2026 count of continued bills (429) equals the HB/SB found in 20271, and 2024's (370) equals the HB/SB found in 20251.

## Calendar and politics

**Calendar.** `config/session_calendar.yaml` now has 2016-2026 plus 2027.
- **Sources:** dates come from the DLS PDFs, parsed by word position with `scripts/recon/parse_calendars.py` (output: `docs/recon/calendar_days.csv`, one row per day with its text). For 2023-2026 they are cross-checked against History:
  - crossover against the "Left in" spikes;
  - the governor's deadline against "Governor's Action Deadline 11:59 p.m., …";
  - the fall carryover deadline against the November "Left in" actions.
- **Pattern found:**
  - Every odd-year calendar from 2007 to 2025 except 2021 puts the filing deadline on day 10, crossover on day 28 and the committee deadline on day 41. Adjournment is day 46 wherever the parser found the "sine die" cell (2011-2025).
  - Even years use days 10, 35, 55 and 60 (2008-2026).
  - The governor's deadline in History is always adjournment + 30 days, and the reconvened session is the sixth Wednesday after adjournment.
  - The 2027 estimates (Feb 9, Feb 22, Feb 27, Mar 29, Apr 7) follow this pattern exactly.
- **Open items:** 2020 adjournment (the session was extended for the budget) and the 2021 regular/special-session handoff are marked `verify`.

**Politics.**
- **No LIS file carries a party code.** Members.csv has house, id and name only, in both eras, so `config/political_context.yaml` cannot be checked against LIS, and **patron party (a core feature) needs another source.**
- Candidates:
  - LegiScan people records (party, CC BY 4.0);
  - the House and Senate clerks' member rosters;
  - a hand-built seed of about 200 members a session.
- The config's veto figures reconcile with LIS as described in Special cases (2024: 201; 2025: 157 + 38; 2026: 8 + 23).
- **Decision (2026-12-17, D-25):** party comes from LegiScan people records for every session, 2016-2027.

**Party spot-check against the official rosters (D-25).** *Roster side done 2026-12-17; LegiScan side filled 2026-12-17 from `dim_member` (2027, through `dim_member_crosswalk`).*
- **Why a spot-check.** Members.csv has no party column in any session (legacy: `MBR_HOU`, `MBR_MBRNO`, `MBR_NAME`, `MBR_MBRID`; new: the first three), so LegiScan party cannot be checked against LIS. The owner chose to check 10 members against the official rosters instead.
- **Sample.** `scripts/recon/party_spot_check_sample.py` draws it from the 2027 Members.csv with a fixed seed (20271): 6 House and 4 Senate members, in `docs/recon/party_spot_check_sample.csv`. Rerunning the script gives the same file. The members were drawn before any party was looked up, and the draw was not repeated.
- **Official sources, read 2026-12-17:**
  - **House:** each delegate's detail page, `https://house.vga.virginia.gov/members/{member_id}`. The list page (`/members`, headed "Members of the 2026 Virginia House of Delegates") prints no party, but the detail pages and the member table (`/member_table`) do. The 2027 House is the one elected in November 2025, so it is the same membership.
  - **Senate:** the roster at `https://apps.senate.virginia.gov/Senator/index.php`.

| member_id | Chamber | Name (Members.csv) | Name on official page | District | Official party | LegiScan party | Match |
|---|---|---|---|---|---|---|---|
| H0266 | House | Sam Rasoul | Sam Rasoul | 38 | D | D | yes |
| H0328 | House | Scott A. Wyatt | Scott A. Wyatt | 60 | R | R | yes |
| H0351 | House | Holly M. Seibold | Holly M. Seibold | 12 | D | D | yes |
| H0372 | House | Destiny LeVere Bolling | Destiny L. LeVere Bolling | 80 | D | D | yes |
| H0389 | House | Nicole Cole | Nicole Cole | 66 | D | D | yes |
| H0408 | House | Sonia Vasquez Luna | Sonia Vásquez Luna | 20 | D | not in LegiScan | n/a (seed) |
| S0019 | Senate | L. Louise Lucas | L. Louise Lucas | 18 | Democrat | D | yes |
| S0067 | Senate | Mamie E. Locke | Mamie E. Locke | 23 | Democrat | D | yes |
| S0132 | Senate | Luther Cifers, III | Luther H. Cifers III | 10 | Republican | R | yes |
| S0135 | Senate | Elizabeth B. Bennett-Parker | Elizabeth Bennett-Parker | 39 | Democrat | D | yes |

- **Sample mix.** The draw gave 8 D and 2 R. With 6 drawn from a 64-36 House and 4 from a 21-19 Senate, the expected number of Republicans is 4.06, and 2 or fewer happens with probability 0.147 (hypergeometric in each chamber). So this mix is ordinary chance, and the draw stands.
- **What the roster read also confirms:**
  - **Senate totals.** The roster lists 40 senators, 21 Democrat and 19 Republican, which matches `config/political_context.yaml` (`senate_seats: "21-19"`).
  - **House totals** were not counted: the member table was too long to read in full.
  - **Member ids.** The House detail-page addresses use the LIS `member_id` (`H0266` and so on), which confirms that LIS ids are the House's own member numbers.
  - **Names** differ only in form: middle initials, an accent, and "III" with or without a comma. Crosswalk matching on names must allow for this.
- **LegiScan result (Phase 2).** All 9 sampled members that LegiScan lists have the official party: no mismatch, so the full 140-member check is not triggered and no LegiScan party is corrected.
  - **H0408 Sonia Vasquez Luna** has no LegiScan people record in any session. She is in `sql/seeds/member_crosswalk_manual.csv` (person key `lis:H0408`), and her 2027 party, D from her official House page, is the one row of `sql/seeds/member_party_overrides.csv`, a gap-fill rather than a correction (D-39); `dim_member` marks it `party_source = 'override'`.
  - **District, not party:** LegiScan gives Bennett-Parker `SD-005`; the Senate roster says District 39. LegiScan's districts are not used for any label or for party, but they are not reliable either: for 2024 and 2025 LegiScan still carries the pre-redistricting numbers (Vivian Watts `HD-039` in 2025, `HD-014` in 2026).
- **Other identity findings from the crosswalk (D-39).**
  - **Emily M. Jordan (S0116)** is LegiScan 19473 "Emily Brewer": LIS H0291 "Brewer, Emily M." (House, 2023) became S0116 in 2024; LegiScan kept the surname Brewer. Mapped in the seed; the Senate roster lists Emily M. Jordan, District 17, Republican, which agrees with LegiScan's SD-017, R.
  - **LegiScan 2027 is missing four sitting delegates** (Luke Torian H0227, Don Scott H0322, Kirk McPike H0406, Andrew Rice H0407) who are in its 2026 list. `dim_member` carries their 2026 record forward (`party_source = 'legiscan_prior_session'`).
  - **LegiScan's 2017 Senate list has 44 people** for 40 seats: four members who left (Miller, Alexander, McEachin, Garrett) and their replacements. Counting people ties the parties 22-22, so the majority-party assertion weights members by roll-call votes cast (`sql/tests/member_majority_party.sql`).

**Budget bills.** `config/excluded_bills.yaml` is filled for 20231, 20241, 20242, 20251, 20261, 20262. They were confirmed by the title "Budget Bill." in Bills.csv. The config's guesses SB29 and SB30 (2026) are confirmed. 20271 has none yet.

## Identity crosswalks

**Members.**
- Ids are stable across sessions: 138 of 138 shared ids keep the same name 2024→2025, 122 of 123 for 2025→2026 (the one difference is a surname change on the same id, H0350), and 139 of 139 for 2026→2027.
- The legacy→new switch is mechanical. Legacy Bills `Patron_id = H173` equals new `H0173`: zero-pad the number to 4 digits (agrees on 3,593 of 3,595 bills in 2024). Legacy Members.csv also carries both forms (`MBR_MBRID = H353`, `MBR_MBRNO = H0353`).
- **Proposed key:** `member_id` = the 5-character padded form.

**Committees.**
- Ids are **not** stable across renames: `H12` Health, Welfare and Institutions (2023) became `H24` Health and Human Services (2024+), and `S03` Judiciary (2023) became `S13` Courts of Justice (2024+).
- History records the Senate merge explicitly: "Moved from Judiciary to Courts of Justice due to a change of the committee name".
- `S06` General Laws appears in 2025 only.
- **Proposed key:** `dim_committee_crosswalk(session_code, com_no) → committee_key`, built by hand from these renames; about 25 committees a session.

**Bills.** `bill_key = session_code:bill_number`. Carryovers keep their number into the next session, so link them by (prior session, same number) plus `Carried_over = Y`.

**LegiScan `people_id`.** A stable person id across sessions, with party, role and district in every session 2016-2027 (see [LegiScan](#legiscan)). `dim_member` keys on it (D-25).

## LegiScan

*Added 2026-12-17 (Phase 1, D-28).* Read from the real datasets before any contract was
written. Numbers come from `scripts/recon/legiscan_profile.py`, which writes
`docs/recon/legiscan_profile.json` (counts and field inventories only, no record text).

**Queries spent:** 15 in December 2026 (3 dataset-list calls, 12 dataset downloads; the 2020
dataset was skipped on the second pass because its `dataset_hash` had not changed). The free tier
allows 10,000 a month (corrected 2026-12-21 from 30,000, D-53).

### The dataset list
`getDatasetList&state=VA` returns 32 Virginia sessions from 2008 onward. Each entry has
`session_id`, `session_name`, `session_title`, `session_tag`, `year_start`, `year_end`, `special`,
`prefile`, `sine_die`, `prior`, `dataset_hash`, `dataset_date`, `dataset_size`,
`dataset_size_csv` and `access_key`.

Session names are short: special sessions are `2021 Special I`, not "Special Session I". The
mapping in `ingest/sources.py` matches name, year and the `special` flag together, and fails if a
session is missing or matches twice:

| `session_code` | LegiScan `session_name` | `session_id` | Role |
|---|---|---|---|
| 20161 … 20221 | `<year> Regular Session` | 1187, 1261, 1519, 1601, 1718, 1759, 1918 | training |
| 20212 | `2021 Special I` | 1828 | training (second half of 2021) |
| 20222 | `2022 Special I` | 1975 | training (the 47 continued 2022 bills, D-27) |
| 20231, 20241 | `2023 Regular Session`, `2024 Regular Session` | 1988, 2113 | overlap check only (D-28) |
| 20271 | `2027 Regular Session` | 2270 | live people records only (D-25, D-28) |

Not used: the other special sessions (2013-2026, e.g. `2020 Special I`, the COVID budget session,
and `2021 Special II`) and 2025-2026, which come from LIS.

Every closed session has `dataset_date` 2021-12-31 or later; 2016-2021 were all rebuilt on
2021-12-31. 2027 has `prefile = 1`, `sine_die = 0` and `dataset_date` 2026-12-13.

### Archive layout
`getDataset` returns JSON with the ZIP base64-encoded under `dataset.zip`. Inside the ZIP:

```
VA/<year>-<year>_<Session_Name>/bill/<bill_number>.json     one bill per file, under key "bill"
VA/<year>-<year>_<Session_Name>/people/<people_id>.json     one member, under key "person"
VA/<year>-<year>_<Session_Name>/vote/<roll_call_id>.json    one roll call, under key "roll_call"
VA/<year>-<year>_<Session_Name>/{LICENSE, README.md, hash.md5}
```

| Session | Bills (all types) | HB | SB | People | Roll calls | History actions |
|---|---|---|---|---|---|---|
| 2016 | 3,287 | 1,392 | 781 | 140 | 7,652 | 40,655 |
| 2017 | 3,201 | 1,201 | 918 | 145 | 8,484 | 42,155 |
| 2018 | 3,722 | 1,610 | 996 | 140 | 9,362 | 45,363 |
| 2019 | 3,332 | 1,243 | 941 | 143 | 9,226 | 44,445 |
| 2020 | 3,911 | 1,734 | 1,096 | 140 | 13,278 | 60,452 |
| 2021 | 1,940 | 846 | 502 | 143 | 3,805 | 18,267 |
| 2021 Sp. I | 1,033 | 378 | 265 | 140 | 5,478 | 23,895 |
| 2022 | 3,143 | 1,364 | 777 | 140 | 9,153 | 43,447 |
| 2022 Sp. I | 363 | 31 | 18 | 140 | 640 | 3,717 |
| 2023 | 3,029 | 1,210 | 852 | 143 | 8,652 | 41,159 |
| 2024 | 3,595 | 1,547 | 737 | 141 | 10,038 | 50,066 |
| 2027 (prefiling) | 497 | 261 | 216 | 138 | 0 | 5,084 |

LegiScan's total bill count equals LIS legacy Bills.csv exactly for 2023 (3,029) and 2024 (3,595),
and the 2022 Sp. I count (363) equals the legacy `221` file. 2027 has 497 bills against 496 in
LIS 20271 Bills.csv (2026-12-14); Phase 2 lists the difference.

### Objects and fields
Field types and empty shares are in `legiscan_profile.json` per session. Across all 12 sessions
the top-level bill fields never change (no field added or dropped, no type change). Nested lists
gain optional fields in later years: `alt_*` on texts, amendments and supplements (3 sessions),
`event_hash` on calendar entries (2), `bioguide_id` and `bio` on some people and sponsors.

* **bill:** `bill_id`, `change_hash`, `session_id`, `session` (object), `url`, `state_link`,
  `completed`, `status`, `status_date`, `progress[]`, `state`, `state_id`, `bill_number`,
  `bill_type` (B, JR, R), `bill_type_id`, `body`, `body_id`, `current_body`, `current_body_id`,
  `title`, `description`, `pending_committee_id`, `committee` (an object when a committee is
  pending, otherwise an empty list), `referrals[]`, `history[]`, `sponsors[]`, `sasts[]`,
  `subjects[]`, `texts[]`, `votes[]`, `amendments[]`, `supplements[]`, `calendar[]`.
* **history[]:** `date`, `action`, `chamber` (H, S, or empty for governor and conference rows,
  whose action text starts `Governor:` or `Conference:`), `chamber_id`, `importance`.
* **sponsors[]:** a full person record plus `sponsor_order` and `sponsor_type_id` (1 = chief
  patron, 2 = co-patron in 2020).
* **texts[]:** `doc_id`, `date`, `type` (Prefiled, Introduced, Comm Sub, Engrossed, Enrolled,
  Chaptered, …), `type_id`, `mime`, `url`, `state_link`, `text_size`, `text_hash`. Metadata only:
  the documents are not in the dataset.
* **person:** `people_id`, `person_hash`, `party_id`, `party`, `role_id`, `role` (Rep, Sen),
  `name`, `first_name`, `middle_name`, `last_name`, `suffix`, `nickname`, `district` (`HD-046`,
  `SD-010`), `ftm_eid`, `votesmart_id`, `opensecrets_id`, `knowwho_pid`, `ballotpedia`,
  `committee_sponsor`, `committee_id`, `state_federal`, `state_id`.
* **roll_call:** `roll_call_id`, `bill_id`, `date`, `desc`, `yea`, `nay`, `nv`, `absent`,
  `total`, `passed`, `chamber`, `chamber_id`, `votes[]` of (`people_id`, `vote_id`,
  `vote_text`: 1 Yea, 2 Nay, 3 NV, 4 Absent).

### Answers to the Phase 1 questions
1. **History order.** History entries carry **no sequence or order field** (keys: `date`,
   `action`, `chamber`, `chamber_id`, `importance`). In every one of the 12 sessions, **no bill's
   list ever goes back in date** (0 adjacent pairs out of 418,705 actions). So, as for LIS (D-22),
   `event_seq` = the action's position in the bill's history list, kept in bronze as
   `history_position`. The wording repeats LIS History (2020 HB1: "Subcommittee recommends
   reporting with substitute (4-Y 2-N)", "Reported from Privileges and Elections with substitute
   (14-Y 8-N)", "Governor: Approved by Governor-Chapter 1149 (effective 7/1/20)"). Two
   differences to handle in Phase 2: the chamber marker is a separate field rather than a
   prefix, and LegiScan adds its own `VOTE: Passage (65-Y 35-N)` rows next to the LIS row for the
   same vote. The overlap check compares same-day order with LIS.
2. **Committee roll calls.** **Yes, committee and subcommittee votes have roll calls**, with
   member-level votes, in every session. 2020: 1,830 subcommittee, 4,647 committee and 6,801
   floor roll calls (classified from the `desc` wording by `roll_kind` in the profile script).
3. **"Placed on … Agenda".** **None in any LegiScan session, 2016-2024** (0 actions). In LIS these
   rows exist only from 2025. LegiScan instead has a `calendar[]` list of committee hearings
   (`type = Hearing`, a date, a placeholder time `00:00`, a location) in 10 of the 12 sessions.
   Whether those are scheduled in advance or recorded after the fact is unknown, so D-29's
   expectation stands: a hearing-schedule feature probably fails the every-source rule.
4. **Introduced text and summary.**
   * The dataset carries **text metadata only**: an "Introduced" or "Prefiled" text entry exists
     for nearly every bill (2020: 3,907 of 3,911; 2027: 496 of 497), with its date and `doc_id`.
   * The document itself costs **one `getBillText` query per document**: about 3,000-3,900 per
     regular session for the introduced versions, about 26,000 for 2016-2024. That fits under
     the 10,000-a-month free tier only if spread over at least three months (corrected 2026-12-21:
     the tier is 10,000, not 30,000, which had made it two months, D-53).
   * **`description` is the current summary, not the introduced one.** For 2023, of 770 HB/SB
     with more than one LIS summary version, 326 have a LegiScan `description` that differs from
     the first version; the matching LIS versions are mostly "Passed House of Origin" (468) and
     "Passed Both Chambers" (262). So `description` and `title` are current-state fields.
5. **People.** **Party, role (chamber) and district are present for every person in every session,
   2016-2027** (no empty values), and every sponsor entry carries a party. Party codes are only
   `D` and `R`. People per session: 138-145, because members who left or joined mid-term appear
   too. 2027 today: 138 people (96 Rep, 42 Sen; 84 D, 54 R) against 140 seats, so the
   live roster differs from the seated membership. Phase 2's crosswalk lists every gap (D-25, D-28 note).

### Timestamp classes (D-28: label sources are never features)

| Field | Class | Notes |
|---|---|---|
| `history[]` (date, action, chamber, position) | `dated` | the event backbone, as LIS History |
| `roll_call` (date, desc, tallies, member votes) | `dated` | |
| `bill.votes[]` | `dated` | summary of the roll calls |
| `progress[]` (date, event) | `dated` | LegiScan's own milestone codes, derived from history; context only |
| `referrals[]` (date, committee) | `dated` | |
| `texts[]` (date, type, doc_id) | `dated` | each version is known from its date |
| `amendments[]`, `supplements[]` | `dated` | present from 2020 onward (7 sessions) |
| `calendar[]` | `dated`, but when the entry was *created* is unknown | see answer 3 |
| `bill_number`, `bill_type`, `body`, `bill_id`, `session` | `static-at-introduction` | |
| `sponsors[]` with `sponsor_order = 1` (chief patron) | `static-at-introduction` | |
| `sponsors[]` co-patrons | `current-only` | as LIS Sponsors |
| `person` (party, role, district, names) | `static` per session | a session's dataset gives party as of its last rebuild; a mid-session party switch would be invisible; Phase 2's party checks (D-25) would surface one |
| `status`, `status_date`, `completed`, `current_body`, `pending_committee_id`, `committee` | **label only** | current state |
| `title`, `description` | **label only** | current version (answer 4) |
| `sasts[]` (same-as/similar-to links) | `current-only` | assigned whenever LegiScan notices; companion detection should use filing data instead |
| `subjects[]` | `current-only` | present in 6 sessions only |
| `change_hash`, `url`, `state_link` | metadata | |

## Risks and recommended changes to Phases 1-3

1. **D-05 historical range.** LIS CSVs give 2023, 2024, 2025 and 2026 as complete regular sessions, plus 2027 live. The planned 2016+ training range and the 2019-2025 backtest folds are impossible from LIS.
   - **Option A, LIS only:** train on 2023-2025, with rolling-origin folds 2024 and 2025 (one fold each) and the one-time test on 2026.
   - **Option B, add LegiScan datasets** (CC BY 4.0, from 2010) for 2016-2022 history. This restores the folds and the 2020-2021 unified-government analog that D-07 relies on. It costs a second ingestion path, mapping LegiScan's action text onto the same patterns, and a check on the overlap years (2023-2024) that the two sources give the same labels.

   Recommendation: B, if the owner registers a free key now.
2. **Stale History in 2027.** If nightly History does not resume on 2027-01-13, the event stream must come from **hourly diffs of Bills.csv `Last_*_action`/`Last_*_actid` fields, Vote.csv, Docket and Subdocket**.
   - Phase 1 should start archiving every hourly blob fetch **now**, to capture prefiling and interim actions with fetch timestamps.
   - The as-of logic must treat a Bills.csv change as an event dated by its action date, never later than the fetch time.
   - Add a freshness check on the HISTORY.CSV Last-Modified to the fail-loud rules. Per D-23, a stale History stops publishing like any other freshness failure. **Consequence:** if History does not resume when session starts, the site will show the last good forecasts with a "stale" notice until it does.
3. **Carryovers need no forecast.** All 443 (429 HB/SB) are already resolved (left in committee, 2026-11-17).
   - Invariant 3 keeps them in scope; the site should show them as resolved.
   - The scorecard should not count them as forecasts, since scoring only open bills at each checkpoint already excludes them.
   - Training rows for odd years should exclude carryovers, which died before day 1.
4. **Use legacy for 2024.** The blob 2024 copy is a lossy migration.
5. **Missing feature sources for 2027.** Code sections (Section.csv) and LIS subject tags (CiBillSubjects) are absent from the new LIS files, and House docket data exists only as History "Placed on … Agenda" events. The registry must mark "Code sections changed" and "LIS subject" as unavailable live. Alternatives are parsing sections from summaries (they cite "§ …" often) or AI tags (Phase 6). Patron party must come from a member seed or LegiScan.
6. **Parsing.** Use a tolerant CSV reader with per-file encodings, quote-repair for known defects, row-count reconciliation, and per-era date parsers. Key events by (bill, date, file order), not by content.
7. **Labels.**
   - Take each bill's final state, not its first terminal-looking event. Continuances, kills and floor defeats are sometimes reversed (21 bills in 2026). For bills continued into a special session, use the special-session file.
   - Date "Left in" deaths to the deadline, not the action date.
   - Treat "Enacted, Chapter n" as enactment.
   - Merge continuation rows.
   - Take `incorporated_into` from `History_refid` (new era) or the parentheses (legacy).
   - Count veto rounds separately.
   - Do not trust `Carried_over`: it stays `Y` on bills that were reconsidered and enacted.
8. **Vote features.** The History ↔ Vote.csv join is complete in legacy and 99.6% in 2026, but only 93.4% in 2025. Vote-id formats also differ by era and by chamber, so parse them explicitly and allow a missing roll call.
