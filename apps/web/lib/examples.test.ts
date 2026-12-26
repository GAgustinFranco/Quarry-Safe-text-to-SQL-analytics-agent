import { readFileSync } from "node:fs";

import { expect, it } from "vitest";

import { EXAMPLE_QUESTIONS } from "./examples";

it("only offers questions with a gold answer on the demo database", () => {
  const gold = readFileSync(new URL("../../api/evals/text_to_sql_gold.json", import.meta.url), "utf8");
  for (const question of EXAMPLE_QUESTIONS) expect(gold).toContain(JSON.stringify(question));
});
