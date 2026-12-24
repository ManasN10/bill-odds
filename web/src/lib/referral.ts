// A bill that is open, still at its first stage and in no committee is waiting for its
// committee referral (D-61). Before the 2027 session, LIS lists such prefiled bills as
// "Committee Referral Pending"; their forecasts are published without committee information,
// and the bill page says so.
import type { BillDetail } from "./contract";

export const REFERRAL_PENDING_TEXT =
  "Not assigned yet. This bill has not been referred to a committee, so its forecast does not use any committee information until the referral is recorded.";

export function awaitingReferral(bill: Pick<BillDetail, "status" | "stage" | "committee">): boolean {
  return bill.status === "open" && bill.stage === 0 && bill.committee === null;
}
