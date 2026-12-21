import Link from "next/link";

export default function NotFound() {
  return (
    <div className="space-y-2">
      <h1 className="text-2xl font-semibold">Page not found</h1>
      <p>
        That bill isn&apos;t in this session&apos;s list. Bill numbers look like HB1234 or SB56.{" "}
        <Link href="/" className="underline">
          See all bills
        </Link>
        .
      </p>
    </div>
  );
}
