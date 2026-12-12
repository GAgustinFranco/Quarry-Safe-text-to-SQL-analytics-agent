import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

import { type AgentEvent, EVENT_SCHEMAS, parseEvent, readEventStream } from "./events";

function streamOf(...chunks: string[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  return new ReadableStream({
    start(controller) {
      for (const c of chunks) controller.enqueue(encoder.encode(c));
      controller.close();
    },
  });
}

async function collect(body: ReadableStream<Uint8Array>): Promise<AgentEvent[]> {
  const out: AgentEvent[] = [];
  for await (const e of readEventStream(body)) out.push(e);
  return out;
}

describe("event union", () => {
  it("matches the POST /runs stream union in openapi.json", () => {
    const doc = JSON.parse(readFileSync(new URL("../../openapi.json", import.meta.url), "utf-8"));
    const stream = doc.paths["/runs"].post.responses["200"].content["text/event-stream"];
    const union = stream.itemSchema.properties.data.contentSchema;
    const names = union.oneOf.map((s: { $ref: string }) => s.$ref.split("/").pop());
    expect(names).toEqual([...EVENT_SCHEMAS]);
    const mappedTypes = Object.keys(union.discriminator.mapping);
    const ok = mappedTypes.map((type) => parseEvent(JSON.stringify({ type, seq: 1 })));
    expect(ok.every((e) => e !== null)).toBe(true);
  });
});

describe("parseEvent", () => {
  it("rejects malformed, unknown or seq-less payloads", () => {
    expect(parseEvent("not json")).toBeNull();
    expect(parseEvent("null")).toBeNull();
    expect(parseEvent('{"type":"nope","seq":1}')).toBeNull();
    expect(parseEvent('{"type":"done"}')).toBeNull();
  });
});

describe("readEventStream", () => {
  it("yields events split across chunks and ignores comments", async () => {
    const events = await collect(
      streamOf(
        ': keep-alive\n\ndata: {"type":"run_started","se',
        'q":1,"run_id":"r"}\n\ndata: {"type":"schema_retrieved","seq":2,"tables":["sales.orders"]}\r\n\r\n',
        'data: {"type":"done","seq":3,"run_id":"r","status":"answered"}\n\n',
      ),
    );
    expect(events.map((e) => e.type)).toEqual(["run_started", "schema_retrieved", "done"]);
    expect(events[1]).toMatchObject({ tables: ["sales.orders"] });
  });

  it("joins multi-line data and flushes a final event without a blank line", async () => {
    const events = await collect(
      streamOf('data: {"type":"error",\ndata: "seq":1,"code":"internal_error","message":"x"}'),
    );
    expect(events).toEqual([{ type: "error", seq: 1, code: "internal_error", message: "x" }]);
  });

  it("skips events it does not know", async () => {
    const events = await collect(streamOf('data: {"type":"future","seq":1}\n\ndata: oops\n\n'));
    expect(events).toEqual([]);
  });
});
