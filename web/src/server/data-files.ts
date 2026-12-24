// Files of the published data tree that the server reads at request time (status.json and the
// day's digest), from the copy deployed with the site.
import "server-only";
import { readFile } from "node:fs/promises";
import path from "node:path";

const DATA = path.join(process.cwd(), "public", "data");
const ALLOWED = /^(status\.json|digest\/[0-9]{4}-[0-9]{2}-[0-9]{2}\.json)$/;

// A file of the tree, or null if it is missing. The paths are built by the code (a date from
// status.json) and checked anyway, so nothing outside public/data can be read.
export async function readData(rel: string): Promise<unknown | null> {
  if (!ALLOWED.test(rel)) throw new Error("unexpected data path");
  try {
    return JSON.parse(await readFile(path.join(DATA, rel), "utf8"));
  } catch (e) {
    if ((e as NodeJS.ErrnoException).code === "ENOENT") return null;
    throw e;
  }
}
