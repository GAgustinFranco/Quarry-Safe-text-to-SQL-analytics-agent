import type { Metadata } from "next";
import type { ReactNode } from "react";

import { SignIn } from "./SignIn";

export const metadata: Metadata = { title: "Try the demo" };

function Check({ children }: { children: ReactNode }) {
  return (
    <li>
      <svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true">
        <path d="M3 8.5l3.2 3.2L13 5" />
      </svg>
      <span>{children}</span>
    </li>
  );
}

export default function LoginPage() {
  return (
    <main id="main" tabIndex={-1} className="login">
      <div className="intro">
        <h1>Ask your database in plain English. Safely.</h1>
        <p>
          Quarry is an AI agent that turns your question into SQL, checks it, runs it without being able to change
          anything, and shows you a table and a chart. The demo answers questions about a sample online store.
        </p>
        <SignIn />
      </div>

      {/* Question and SQL are item q074 of apps/api/evals/text_to_sql_gold.json. */}
      <section className="example" aria-labelledby="example-title">
        <h2 id="example-title">What happens to a question</h2>
        <h3>You ask</h3>
        <p>Which 5 customers spent the most in 2025, and how much?</p>
        <h3>Quarry writes the SQL</h3>
        <pre className="sql">
          <mark>SELECT</mark>
          {` customer_id,
       SUM(total_amount) AS revenue
FROM `}
          <mark>orders</mark>
          {`
WHERE status NOT IN
      ('cancelled', 'refunded')
  AND order_date >= '2025-01-01'
  AND order_date < '2026-01-01'
GROUP BY customer_id
ORDER BY revenue DESC, customer_id
`}
          <mark>LIMIT 5</mark>
        </pre>
        <h3>It checks the SQL before running it</h3>
        <ul>
          <Check>
            One statement, and it is a <code>SELECT</code>
          </Check>
          <Check>
            <code>orders</code> is on the list of allowed tables
          </Check>
          <Check>
            <code>LIMIT 5</code> is under the row cap
          </Check>
          <Check>The database role can only read</Check>
        </ul>
      </section>
    </main>
  );
}
