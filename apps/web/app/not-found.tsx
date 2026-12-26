import type { Metadata } from "next";
import Link from "next/link";

export const metadata: Metadata = { title: "Page not found" };

export default function NotFound() {
  return (
    <main id="main" tabIndex={-1} className="chat">
      <section className="empty-chat">
        <h1>This page does not exist</h1>
        <p className="muted">The address may be wrong, or the page may have moved.</p>
        <p>
          <Link href="/">Go to the chat</Link>
        </p>
      </section>
    </main>
  );
}
