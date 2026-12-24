import type { Metadata } from "next";
import { TrackView } from "@/components/Tracked";
import Link from "next/link";
import {
  CLIP_SENTENCE,
  EXPLAIN_SENTENCE,
  STEPS_SENTENCE,
  TESTING_SENTENCE,
  TRAINING_SENTENCE,
} from "@/content/methodology";
import { CALIBRATION, REFLEXIVITY, SEEN_2026, VERSIONING, WEAK_SPOTS } from "@/content/modelCard";
import { getMeta } from "@/lib/data";

export const metadata: Metadata = {
  title: "Methodology",
  description: "How Bill Odds forecasts each bill's chance of becoming law, in plain English.",
  alternates: { canonical: "/methodology" },
};

const MODEL_CARD_URL = "https://github.com/ManasN10/bill-odds/blob/main/docs/MODEL_CARD.md";

function Section({ id, title, children }: { id: string; title: string; children: React.ReactNode }) {
  return (
    <section aria-labelledby={id} className="space-y-2">
      <h2 id={id} className="text-lg font-semibold text-slate-900">
        {title}
      </h2>
      {children}
    </section>
  );
}

export default async function MethodologyPage() {
  const meta = await getMeta();
  return (
    <div className="max-w-3xl space-y-8 text-slate-800">
      <TrackView event="methodology_viewed" />
      <header className="space-y-2">
        <h1 className="text-2xl font-semibold tracking-tight">Methodology</h1>
        <p className="text-lg">
          Every House and Senate bill of the {meta.session_year} session gets a chance of becoming law, worked out the same way for
          every bill. This page explains how, without math. The{" "}
          <a href={MODEL_CARD_URL} className="underline underline-offset-2">
            model card
          </a>{" "}
          has the full technical detail.
        </p>
      </header>

      <Section id="what" title="What the number means">
        <p>
          The chance that this bill number receives a chapter in the Acts of Assembly, the official sign that it became law. A bill
          folded into another bill (incorporated) counts as not becoming law, even if its text survives in the other bill; its page
          links to the bill it joined. A forecast of 30% means that of many bills given 30%, about 3 in 10 should become law. It is
          not a judgment of whether a bill should pass.
        </p>
      </Section>

      <Section id="ml" title="How machine learning is used">
        <p>
          Machine learning here means a computer program that finds patterns in past bills and uses them to estimate chances for new
          ones. Nobody sets the weights of the factors by hand. {TRAINING_SENTENCE} For each bill and day, the program sees only what
          was publicly known by the end of that day: the bill&apos;s stage, its committee and that committee&apos;s past record, votes
          so far, recent actions, deadlines, and the patron&apos;s party position. It also sees what happened to the bill in the end,
          and learns which patterns went with bills that became law.
        </p>
        <p>
          A bill becomes law in four steps: it clears its first committee, passes its own chamber, passes the other chamber, and is
          signed (or allowed to become law) by the governor. {STEPS_SENTENCE} A logistic regression adds up the factors with learned
          weights; gradient-boosted trees combine many small yes-or-no rules, each correcting the ones before. The chance of becoming
          law is the product of the chances of the steps still ahead, so a bill already through committee only needs the rest.
        </p>
        <p>{CLIP_SENTENCE}</p>
        <p>
          Before the session, the models are trained once more, with {meta.session_year - 1} included, and frozen. During the session
          the models do not change; only the bills&apos; information does, and every forecast is recomputed from the latest official
          data files. Any later change to the models is published as a new, labeled version.
        </p>
      </Section>

      <Section id="explain" title="Why a forecast is what it is">
        <p>
          {EXPLAIN_SENTENCE} The sizes overlap, so they do not add up to the forecast. These are patterns the model learned from past
          sessions, not causes: a factor that went with failure in the past does not make a bill fail.
        </p>
      </Section>

      <Section id="test" title="How it was tested">
        <p>
          {TESTING_SENTENCE} The{" "}
          <Link href="/scorecard" className="underline underline-offset-2">
            scorecard
          </Link>{" "}
          shows both, labeled, with the weak spots. The {meta.session_year} forecasts will be graded by rules fixed before the
          session.
        </p>
        <p>{SEEN_2026}</p>
      </Section>

      <Section id="calibration" title="Calibration">
        <p>{CALIBRATION}</p>
      </Section>

      <Section id="limitations" title="Limitations">
        <ul className="list-disc space-y-1 pl-5">
          {WEAK_SPOTS.map((w) => (
            <li key={w.title}>
              <span className="font-medium text-slate-900">{w.title}.</span> {w.text}
            </li>
          ))}
          <li>
            <span className="font-medium text-slate-900">Reflexivity.</span> {REFLEXIVITY}
          </li>
        </ul>
      </Section>

      <Section id="versions" title="Versions, corrections and provenance">
        {VERSIONING.map((t) => (
          <p key={t}>{t}</p>
        ))}
        <p>
          <span className="font-medium text-slate-900">Changelog.</span>{" "}
          {meta.preview
            ? "No version has been published yet. This preview shows the candidate model, which is not v1.0."
            : `Published: ${meta.model_version}.`}
        </p>
        <p>
          <span className="font-medium text-slate-900">Corrections.</span> None so far. A correction to published data
          will be listed here with its date; the forecasts already published stay in the audit log as they were.
        </p>
        <p>
          <span className="font-medium text-slate-900">Checking a forecast.</span> Once forecasts are live, each published
          snapshot is stored in the repository&apos;s public <code>audit-log</code> branch and signed with a GitHub build
          provenance attestation, so anyone can confirm when it was made: <code>gh attestation verify &lt;file&gt; --repo
          ManasN10/bill-odds</code>.
        </p>
      </Section>

      <Section id="not-used" title="What it does not use">
        <p>
          A factor is used only if it can be measured the same way in every past session and live. Left out for that reason, among
          others: hearing schedules, fiscal impact statements, members&apos; seniority, committee chairs, &ldquo;by request&rdquo;
          bills, numbers of co-patrons, the Code sections a bill changes, subject tags, and similar earlier bills. The model never
          reads a bill&apos;s text, news coverage or anyone&apos;s opinion of the bill.
        </p>
      </Section>

      <Section id="ai" title="AI-written summaries">
        <p>
          No AI-written summaries are shown yet. Bill titles and summaries on this site come from the Legislative Information
          System. If AI-written summaries are added later, each will be labeled as AI-generated.
        </p>
      </Section>

      <Section id="neutral" title="Neutrality">
        <p>
          One method for every bill. Party enters the model as facts about the patron: the patron&apos;s party, whether it holds the
          majority, and whether it is the governor&apos;s. The model can therefore learn a difference between the parties&apos; bills that
          majority status does not explain. The site shows party as a letter, never as a color.
        </p>
      </Section>

      <Section id="data" title="Data">
        <p>
          Bills, actions, votes and dockets come from the{" "}
          <a href={meta.source_url} className="underline underline-offset-2">
            Virginia Legislative Information System data files
          </a>
          . Sessions before 2023 come from LegiScan (CC BY 4.0). Only derived data is published; you can{" "}
          <Link href="/download" className="underline underline-offset-2">
            download the forecasts
          </Link>
          .
        </p>
      </Section>
    </div>
  );
}
