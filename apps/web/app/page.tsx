import { apiBaseUrl } from "@/lib/config";

export default function HomePage() {
  return (
    <main>
      <h1>Quarry</h1>
      <p>Ask your database in plain English. Safely.</p>
      <p>API: {apiBaseUrl()}</p>
    </main>
  );
}
