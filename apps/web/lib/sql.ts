export type SqlPart = { kind: "keyword" | "string" | "number" | "comment" | "plain"; text: string };

const KEYWORDS = new Set(
  `all and any array as asc between by case cast cross current_date current_timestamp desc distinct
  else end except exists extract false fetch filter first following for from full group having ilike in inner
  intersect interval is join last lateral left like limit natural not null nulls offset on or order outer over
  partition preceding range recursive right rows select some then true unbounded union using values when where
  window with within`.split(/\s+/),
);

// Comments, 'strings', "identifiers", words and numbers. An unclosed quote or comment runs to the end.
const TOKEN =
  /(--[^\n]*|\/\*[\s\S]*?(?:\*\/|$))|('(?:[^']|'')*'?)|"(?:[^"]|"")*"?|(\.?[\p{L}_][\p{L}\p{N}_$]*)|(\d+(?:\.\d+)?(?:e[+-]?\d+)?)/giu;

/**
 * Split SQL into parts to colour. It only labels text, so a wrong label can never change the query:
 * the parts joined together are always the input. The API validates the SQL, not this.
 */
export function highlightSql(sql: string): SqlPart[] {
  const parts: SqlPart[] = [];
  let end = 0;
  const plain = (text: string) => {
    if (!text) return;
    const last = parts.at(-1);
    if (last?.kind === "plain") last.text += text;
    else parts.push({ kind: "plain", text });
  };
  for (const match of sql.matchAll(TOKEN)) {
    const [text, comment, string, word, number] = match;
    plain(sql.slice(end, match.index));
    end = match.index + text.length;
    // A word after a dot is a column (`o.date`), so it never matches a keyword.
    const kind = comment ? "comment" : string ? "string" : number ? "number" : word && KEYWORDS.has(word.toLowerCase()) ? "keyword" : null;
    if (kind) parts.push({ kind, text });
    else plain(text);
  }
  plain(sql.slice(end));
  return parts;
}
