import test from "node:test"
import assert from "node:assert/strict"
import { streamChat, ApiError } from "../src/api.ts"

// Exercise only the wire decoder. The browser walkthrough uses the live API.
function response(t, text) {
  const bytes = new TextEncoder().encode(text)
  const stream = new ReadableStream({
    start(controller) {
      for (const byte of bytes) controller.enqueue(Uint8Array.of(byte))
      controller.close()
    },
  })
  t.mock.method(globalThis, "fetch", async () =>
    new Response(stream, {headers: {"Content-Type": "text/event-stream"}}))
}

test("split UTF-8, CRLF, comments and multi-line data preserve event order", async t => {
  response(t, ': ping\r\n\r\nevent: text_delta\r\ndata: {\r\ndata: "text":"₹92"}\r\n\r\n' +
    'event: done\ndata: {"turn_id":"turn"}\n\n')
  const events = []
  await streamChat("", "preview", undefined, event => events.push(event))
  assert.deepEqual(events, [
    {event: "text_delta", data: {text: "₹92"}},
    {event: "done", data: {turn_id: "turn"}},
  ])
})

test("incomplete approval stream fails without replaying a request", async t => {
  response(t, 'event: tool_start\ndata: {"name":"place_order"}\n\nevent: done\n\n')
  await assert.rejects(streamChat("", "yes", "turn", () => {}), /interrupted/)
  assert.equal(fetch.mock.calls.length, 1)
  assert.deepEqual(JSON.parse(fetch.mock.calls[0].arguments[1].body), {message:"yes", reply_to:"turn"})
})

test("expired authentication is reported before reading any chat events", async t => {
  t.mock.method(globalThis, "fetch", async () => Response.json({message:"Expired"}, {status:401}))
  await assert.rejects(streamChat("", "preview", undefined, assert.fail),
    e => e instanceof ApiError && e.status === 401)
})
