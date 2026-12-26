import { describe, expect, it } from "vitest";

import { highlightSql } from "./sql";

const kinds = (sql: string) => highlightSql(sql).filter((p) => p.kind !== "plain").map((p) => [p.kind, p.text]);

describe("highlightSql", () => {
  it("labels keywords, strings, numbers and comments", () => {
    expect(kinds("SELECT o.date, t1.x FROM t1 WHERE n = 'it''s' LIMIT 10 -- end")).toEqual([
      ["keyword", "SELECT"],
      ["keyword", "FROM"],
      ["keyword", "WHERE"],
      ["string", "'it''s'"],
      ["keyword", "LIMIT"],
      ["number", "10"],
      ["comment", "-- end"],
    ]);
  });

  it("does not read keywords inside identifiers, strings or comments", () => {
    expect(kinds(`"select" /* from */ 'where'`)).toEqual([
      ["comment", "/* from */"],
      ["string", "'where'"],
    ]);
  });

  it("always gives back the exact input", () => {
    for (const sql of ["", "select 'open", "/* open", '"open', "a\r\n\tб <img src=x onerror=alert(1)> 1e5 $1 ::int", "x".repeat(5000)]) {
      expect(highlightSql(sql).map((p) => p.text).join("")).toBe(sql);
    }
  });
});
