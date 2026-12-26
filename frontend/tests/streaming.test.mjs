import test from "node:test";
import assert from "node:assert/strict";
import { SSEClient } from "../js/streaming.js";

globalThis.localStorage = { getItem: () => null };

test("SSE handles CRLF frames and waits for the final compare completion", async (t) => {
  t.mock.method(globalThis, "fetch", async () => new Response(
    'event: token\r\ndata: {"text":"hi"}\r\n\r\n' +
    'event: done\r\ndata: {"slot":"a"}\r\n\r\n' +
    'event: done\r\ndata: {}\r\n\r\n'
  ));
  const client = new SSEClient();
  const events = [];
  let end;
  client.onEvent = (event, data) => events.push([event, data]);
  client.onEnd = (info) => { end = info; };
  await client.send({ message: "hello" });
  assert.equal(events.length, 3);
  assert.equal(events[0][1].text, "hi");
  assert.equal(end.completed, true);
  assert.equal(client.active, false);
});

test("failed requests release the busy state", async (t) => {
  t.mock.method(globalThis, "fetch", async () => { throw new Error("offline"); });
  const client = new SSEClient();
  let error, end;
  client.onError = (message) => { error = message; };
  client.onEnd = (info) => { end = info; };
  await client.send({ message: "hello" });
  assert.ok(error);
  assert.equal(end.aborted, false);
  assert.equal(client.active, false);
});
