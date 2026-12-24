"""Write a synthetic website data tree for CI: made-up bills, committees and legislators that
satisfy the web contract (D-51), so the site can be built and its browser tests run on a machine
with no LIS data (invariant 6).

    uv run python scripts/ci_web_fixture.py [--out web/public/data]

Nothing here is a forecast. Bill titles, names and numbers are invented; the tree is marked as a
preview ("Synthetic test data ...") on every page, and the publishing guard refuses any tree with
a preview (pipeline/guard.py), so this data can never reach the live site. The scorecard is the
real one, built from the committed reports, because its numbers are already public.

The bills cover every state a page can show: open with stage chances and drivers, open with a
short history, awaiting an official record, enacted, failed, incorporated and continued.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import random
from pathlib import Path

import yaml

from model import publish as pub
from model import scorecard
from model import web_contract as wc
from model.baselines import training_years

REPO_ROOT = Path(__file__).resolve().parents[1]
SESSION = "20271"
NOTE = "Synthetic test data for automated checks. These are not forecasts and not live yet."
NOW = dt.datetime(2027, 1, 20, 15, 0, tzinfo=dt.UTC)
TODAY = dt.date(2027, 1, 20)
SUBJECTS = [
    "Education",
    "Transportation",
    "Elections",
    "Housing",
    "Taxation",
    "Health care",
    "Agriculture",
    "Criminal procedure",
    "Environment",
    "Public safety",
]
DETAILS = [
    "licensure requirements",
    "reporting standards",
    "advisory council established",
    "local authority clarified",
    "penalties adjusted",
    "notice requirements",
    "grant program created",
    "definitions updated",
]
SURNAMES = [
    "Abbott",
    "Barrow",
    "Castillo",
    "Dunmore",
    "Ellery",
    "Fairfax",
    "Garland",
    "Hollins",
    "Iverson",
    "Jessup",
    "Kendrick",
    "Lathrop",
]
PARTIES = ["D", "R"]
COMMITTEES = [
    ("S:Finance and Appropriations", True),
    ("H:Appropriations", True),
    ("H:Education", False),
    ("S:Rules", False),
]


def season(rng: random.Random, year: int) -> wc.CommitteeSeason:
    n = rng.randint(40, 300)
    killed, quiet, sub = rng.randint(5, n // 2), rng.randint(0, n // 5), rng.randint(0, 5)
    reported = n - killed - quiet
    amended = rng.randint(0, max(reported, 0))
    votes = rng.randint(10, 80)
    return wc.CommitteeSeason(
        session_year=year,
        n_bills_referred=n,
        n_killed=killed,
        kill_rate=killed / n,
        n_no_vote_deaths=quiet,
        no_vote_death_rate=quiet / n,
        n_killed_in_subcommittee=min(sub, killed),
        subcommittee_kill_share=min(sub, killed) / killed,
        n_reported=reported,
        n_reported_amended=amended,
        friction_rate=amended / reported if reported else None,
        median_days_to_first_action=float(rng.randint(3, 20)),
        n_stays_no_action=quiet,
        n_votes_party_known=votes,
        party_line_vote_share=rng.random(),
    )


def member_season(rng: random.Random, year: int, chamber: str, party: str, n: int):
    m = sorted((rng.randint(0, n) for _ in range(4)), reverse=True)
    rate = lambda k: k / n if n else None  # noqa: E731
    med = {j: rng.uniform(0.2, 0.6) for j in (1, 2, 3, 4)}
    vs = {j: (rate(m[j - 1]) - med[j]) if n else None for j in (1, 2, 3, 4)}
    return wc.MemberSeason(
        session_year=year,
        chamber=chamber,
        party=party,
        n_bills=n,
        n_m1=m[0],
        n_m2=m[1],
        n_m3=m[2],
        n_m4=m[3],
        **{f"rate_m{j}": rate(m[j - 1]) for j in (1, 2, 3, 4)},
        **{f"chamber_median_rate_m{j}": med[j] for j in (1, 2, 3, 4)},
        **{f"rate_m{j}_vs_chamber": vs[j] for j in (1, 2, 3, 4)},
        **{f"party_median_rate_m{j}": rng.uniform(0.2, 0.6) for j in (1, 2, 3, 4)},
        n_party_members_with_bills=rng.randint(10, 50),
        n_bills_bipartisan=rng.randint(0, n),
        bipartisan_copatron_index=rng.random(),
        les_score=rng.uniform(0, 3),
    )


def build(seed: int = 0) -> dict[str, wc.Contract]:
    rng = random.Random(seed)
    cal = yaml.safe_load((REPO_ROOT / "config" / "session_calendar.yaml").read_text())
    raw = cal["sessions"][SESSION]["dates"]
    day = lambda k: dt.date.fromisoformat(str(raw[k].get("date") or raw[k]["datetime"])[:10])  # noqa: E731
    dates = {
        "day_1": day("day_1"),
        "crossover_date": day("crossover"),
        "adjournment_date": day("adjournment_sine_die"),
        "scheduled_length_days": 46,
    }
    members = []
    for i, name in enumerate(SURNAMES):
        chamber = "House" if i < 8 else "Senate"
        members.append(
            {
                "key": str(90001 + i),
                "name": f"Pat {name}",
                "chamber": chamber,
                "party": PARTIES[i % 2],
                "district": str(i + 1),
            }
        )
    families = {
        f: {"name": f.split(":")[1], "chamber": pub.CHAMBERS[f[0]], "money": m}
        for f, m in COMMITTEES
    }
    # 120 bills: enough that the sitemap passes the link test's floor of 100 routes.
    states = (
        ["open"] * 90
        + ["awaiting_record"] * 4
        + ["enacted"] * 8
        + ["failed"] * 14
        + ["incorporated"] * 2
        + ["continued"] * 2
    )
    rows, payloads, movers, new_bills, docket = [], {}, [], [], []
    refs_by_fam: dict[str, list[wc.BillRef]] = {}
    refs_by_member: dict[str, list[wc.BillRef]] = {}
    for i, status in enumerate(states):
        chamber = "House" if i % 3 else "Senate"
        number = f"{'HB' if chamber == 'House' else 'SB'}{i + 1}"
        patron = members[(i * 5) % len(members)] if i % 7 else members[0]
        title = f"{SUBJECTS[i % len(SUBJECTS)]}; {DETAILS[i % len(DETAILS)]}"
        filed = (
            dates["day_1"] - dt.timedelta(days=rng.randint(0, 40))
            if i % 4
            else TODAY - dt.timedelta(days=i % 5)
        )
        n_days = 1 if i in (5, 6) else max(1, min(30, (TODAY - filed).days))
        stage = 0 if status in ("failed", "continued", "incorporated") else rng.randint(0, 3)
        if status == "enacted":
            stage = 4
        p = round(rng.uniform(0.02, 0.95), 6) if status == "open" else None
        trajectory = []
        if p is not None:
            q = rng.uniform(0.05, 0.9)
            for k in range(n_days):
                q = min(0.98, max(0.01, q + rng.uniform(-0.04, 0.04)))
                trajectory.append(
                    wc.TrajectoryPoint(
                        date=TODAY - dt.timedelta(days=n_days - 1 - k), p_law=round(q, 6)
                    )
                )
            trajectory[-1] = wc.TrajectoryPoint(date=TODAY, p_law=p)
        change = pub.change_24h([(t.date, t.p_law) for t in trajectory], TODAY) if p else None
        # Every seventh open first-stage bill awaits its committee referral (D-61).
        referred = i % 7 != 3
        fam = (
            COMMITTEES[i % len(COMMITTEES)][0]
            if status == "open" and stage == 0 and referred
            else None
        )
        committee = (
            wc.Committee(name=families[fam]["name"], chamber=families[fam]["chamber"])
            if fam
            else None
        )
        events = [wc.BillEvent(date=filed, kind="filed", text="Prefiled and ordered printed")]
        events.append(
            wc.BillEvent(
                date=max(filed, TODAY - dt.timedelta(days=2)),
                kind="referred",
                text="Referred to Committee",
            )
        )
        outcome = awaiting = None
        if status == "awaiting_record":
            awaiting = wc.AwaitingRecord(
                deadline="crossover", deadline_date=dates["crossover_date"]
            )
        elif status != "open":
            reason = {
                "enacted": "approved_by_governor",
                "failed": "passed_by_indefinitely",
                "incorporated": "incorporated",
                "continued": "continued",
            }[status]
            outcome = wc.Outcome(
                status=status,
                date=TODAY - dt.timedelta(days=1),
                reason=reason,
                chapter_number=10 + i if status == "enacted" else None,
                incorporated_into="HB2" if status == "incorporated" else None,
            )
        stage_p = drivers = None
        if p is not None and i % 5:
            stage_p = wc.StageProbabilities(
                **{
                    f"p{j}": (None if j <= stage else round(rng.uniform(0.3, 0.95), 6))
                    for j in (1, 2, 3, 4)
                }
            )
            drivers = wc.Drivers(
                up=[
                    wc.Driver(
                        group="committee",
                        effect=0.05,
                        text="Its committee reported most similar bills in 2025.",
                    )
                ],
                down=[
                    wc.Driver(
                        group="timing", effect=-0.03, text="It was filed late in the session."
                    )
                ],
                note=pub.DRIVERS_NOTE,
            )
        row = wc.IndexRow(
            bill_number=number,
            title_short=title,
            chamber=chamber,
            patron_name=patron["name"],
            patron_party=patron["party"],
            stage=stage,
            stage_label=wc.STAGE_LABELS[stage],
            p_law=p,
            tier=wc.tier(p) if p else None,
            status=status,
            is_carryover=i == 25,
            updated_at=TODAY - dt.timedelta(days=1),
            p_law_change_24h=change,
        )
        rows.append(row)
        payloads[f"bills/{number}.json"] = wc.BillDetail(
            **row.model_dump(),
            schema_version=wc.SCHEMA_VERSION,
            model_version="synthetic",
            generated_at_utc=NOW,
            title_full=f"A BILL relating to {title.lower()}.",
            lis_url=f"https://lis.virginia.gov/bill-details/{SESSION}/{number}",
            summaries=wc.Summaries(introduced=f"Synthetic summary of {number}.", latest=None),
            patrons=[wc.Patron(name=patron["name"], party=patron["party"], role="chief_patron")],
            committee=committee,
            next_hearing=wc.Hearing(date=TODAY + dt.timedelta(days=2), committee=committee)
            if committee and i % 2
            else None,
            committee_record=wc.CommitteeRecord(
                session_year=2025, n_bills_referred=120, kill_rate=0.4, no_vote_death_rate=0.1
            )
            if committee
            else None,
            companions=[],
            events=events,
            forecast_as_of=TODAY if p else None,
            stage_probabilities=stage_p,
            trajectory=trajectory,
            drivers=drivers,
            awaiting=awaiting,
            outcome=outcome,
        )
        ref = wc.BillRef(bill_number=number, title_short=title, status=status, p_law=p)
        if fam:
            refs_by_fam.setdefault(fam, []).append(ref)
            if i % 2:
                docket.append(
                    wc.DocketItem(
                        bill_number=number, title_short=title, committee=committee, p_law=p
                    )
                )
        refs_by_member.setdefault(patron["key"], []).append(ref)
        if change is not None and abs(change) >= pub.MOVER_MIN_CHANGE:
            movers.append(
                wc.Mover(
                    bill_number=number,
                    title_short=title,
                    p_law=p,
                    change_24h=change,
                    latest_action=wc.LatestAction(
                        date=row.updated_at, text="Referred to Committee"
                    ),
                )
            )
        if filed > TODAY - dt.timedelta(days=pub.NEW_BILL_DAYS):
            new_bills.append(
                wc.NewBill(bill_number=number, title_short=title, first_seen=filed, p_law=p)
            )
    comparison = 2025
    summaries = []
    for fam, info in families.items():
        seasons = [season(rng, y) for y in range(2016, 2027)]
        open_now = refs_by_fam.get(fam, [])
        summary = wc.CommitteeSummary(
            id=pub.committee_slug(fam),
            family_key=fam,
            name=info["name"],
            chamber=info["chamber"],
            is_money_committee=info["money"],
            now=wc.CommitteeNow(
                n_open_now=len(open_now),
                next_deadline=dates["crossover_date"],
                days_to_next_deadline=(dates["crossover_date"] - TODAY).days,
            ),
            comparison=next(s for s in seasons if s.session_year == comparison),
        )
        summaries.append(summary)
        payloads[f"committees/{summary.id}.json"] = wc.CommitteeDetail(
            **summary.model_dump(),
            schema_version=wc.SCHEMA_VERSION,
            generated_at_utc=NOW,
            seasons=seasons,
            bills=open_now,
        )
    payloads["committees.json"] = wc.Committees(
        schema_version=wc.SCHEMA_VERSION,
        generated_at_utc=NOW,
        session_year=2027,
        comparison_year=comparison,
        committees=summaries,
    )
    msum = []
    for k, m in enumerate(members):
        n = 25 - 2 * k if k < 6 else 3 + k % 4  # half ranked (10+ bills), half not
        seasons = [member_season(rng, y, m["chamber"], m["party"], n) for y in (2024, 2025, 2026)]
        s = wc.MemberSummary(
            id=pub.member_slug(m["key"]),
            person_key=m["key"],
            name=m["name"],
            chamber=m["chamber"],
            party=m["party"],
            district=m["district"],
            n_bills_now=len(refs_by_member.get(m["key"], [])),
            comparison=seasons[-1],
        )
        msum.append(s)
        payloads[f"legislators/{s.id}.json"] = wc.MemberDetail(
            **s.model_dump(),
            schema_version=wc.SCHEMA_VERSION,
            generated_at_utc=NOW,
            seasons=seasons,
            bills=refs_by_member.get(m["key"], []),
        )
    payloads["legislators.json"] = wc.Legislators(
        schema_version=wc.SCHEMA_VERSION,
        generated_at_utc=NOW,
        session_year=2027,
        comparison_year=2026,
        min_bills_to_rank=pub.MIN_BILLS_TO_RANK,
        members=msum,
    )
    payloads["scorecard.json"] = scorecard.build(NOW)
    payloads["home.json"] = wc.Home(
        schema_version=wc.SCHEMA_VERSION,
        generated_at_utc=NOW,
        movers=sorted(movers, key=lambda m: (-abs(m.change_24h), pub.bill_sort_key(m.bill_number)))[
            : pub.MOVERS_MAX
        ],
        docket_date=TODAY,
        on_docket=docket,
        new_since=TODAY - dt.timedelta(days=pub.NEW_BILL_DAYS - 1),
        new_bills=sorted(
            new_bills, key=lambda n: (-n.first_seen.toordinal(), pub.bill_sort_key(n.bill_number))
        ),
    )
    payloads["bills/index.json"] = wc.BillIndex(
        schema_version=wc.SCHEMA_VERSION,
        generated_at_utc=NOW,
        model_version="synthetic",
        session_code=SESSION,
        bills=rows,
    )
    text = pub.download_csv(payloads).encode()
    site = yaml.safe_load((REPO_ROOT / "config" / "site.yaml").read_text())
    counts = {k: sum(r.status == k for r in rows) for k in wc.Counts.model_fields if k != "bills"}
    payloads["meta.json"] = wc.Meta(
        schema_version=wc.SCHEMA_VERSION,
        generated_at_utc=NOW,
        model_name="synthetic",
        model_version="synthetic",
        training_sessions=training_years(),
        session_code=SESSION,
        session_year=2027,
        data_through_date=TODAY,
        calendar=pub.calendar(SESSION),
        session_clock=pub.session_clock(dates, TODAY),
        counts=wc.Counts(bills=len(rows), **counts),
        preview=wc.Preview(note=NOTE, as_of=TODAY),
        data_notice=site["publish"]["bills_only_notice"],  # so the browser tests see it
        download=wc.Download(
            path=pub.download_path(SESSION),
            sha256=hashlib.sha256(text).hexdigest(),
            bytes=len(text),
            rows=len(rows),
        ),
        site=wc.Site(
            name=site["site"]["name"],
            url=site["site"]["url"],
            owner_name=site["site"]["owner_name"],
            contact_email=site["site"]["contact_email"],
        ),
        attribution=site["publish"]["attribution"],
        source_url=site["publish"]["source_url"],
    )
    payloads["status.json"] = wc.Status(
        schema_version=wc.SCHEMA_VERSION,
        generated_at_utc=NOW,
        run_started_at_utc=NOW,
        run_seconds=0.0,
        data_through_date=TODAY,
        stale_after_minutes=int(site["publish"]["stale_after_minutes"]),
        lis_files=[],
        pipeline_lag=wc.PipelineLag(
            window_days=7,
            n_deploys=40,
            median_minutes=28.0,
            p95_minutes=71.0,
            max_minutes=96.0,
            target_minutes=90,
            share_within_target=0.975,
        ),
        overdue_records=[],
        stages=[],
        tables=[],
        history=[],
    )
    return payloads


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=pub.WEB_DATA)
    args = ap.parse_args(argv)
    payloads = build()
    pub.write_tree(payloads, args.out)  # validated against the committed schemas on the way
    print(f"wrote {len(payloads)} synthetic files to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
