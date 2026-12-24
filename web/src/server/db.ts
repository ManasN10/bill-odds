// The database, behind a two-method interface so the alert logic runs the same against Neon in
// production and against PGlite (Postgres compiled to WebAssembly) in the tests (D-19).
import "server-only";

export type Row = Record<string, unknown>;

export interface Queryable {
  query<T extends Row = Row>(text: string, params?: unknown[]): Promise<T[]>;
}

export interface Db extends Queryable {
  // Runs fn inside BEGIN ... COMMIT; any throw rolls the whole thing back.
  transaction<R>(fn: (q: Queryable) => Promise<R>): Promise<R>;
  close(): Promise<void>;
}

// Neon over WebSockets. One pool per request: serverless functions do not keep connections
// between invocations, so the handler closes it when done.
export async function neonDb(connectionString: string): Promise<Db> {
  const { Pool } = await import("@neondatabase/serverless");
  const pool = new Pool({ connectionString });
  return {
    async query<T extends Row>(text: string, params: unknown[] = []) {
      return (await pool.query(text, params)).rows as T[];
    },
    async transaction<R>(fn: (q: Queryable) => Promise<R>) {
      const client = await pool.connect();
      try {
        await client.query("BEGIN");
        const out = await fn({
          query: async <T extends Row>(text: string, params: unknown[] = []) =>
            (await client.query(text, params)).rows as T[],
        });
        await client.query("COMMIT");
        return out;
      } catch (e) {
        await client.query("ROLLBACK");
        throw e;
      } finally {
        client.release();
      }
    },
    close: () => pool.end(),
  };
}
