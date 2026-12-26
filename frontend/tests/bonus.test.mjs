import test from "node:test"
import assert from "node:assert/strict"
import {streamOrder} from "../src/api.ts"
import {dictate, speak} from "../src/voice.ts"

function delivery(t, statuses) {
  const text = statuses.map(([order_id, status]) =>
    "event: status_update\ndata: " + JSON.stringify({order_id, status}) + "\n\n"
  ).join("") + "event: done\ndata: {}\n\n"
  t.mock.method(globalThis, "fetch", async () =>
    new Response(text, {headers: {"Content-Type": "text/event-stream"}}))
}

test("status subscription uses a bearer header and reaches a terminal stage", async t => {
  delivery(t, [["a","PLACED"], ["a","ACCEPTED"], ["a","CANCELLED"]])
  const events = []
  await streamOrder("test", "a", new AbortController().signal, x => events.push(x.status))
  assert.deepEqual(events, ["PLACED", "ACCEPTED", "CANCELLED"])
  const [url, options] = fetch.mock.calls[0].arguments
  assert.equal(url, "/api/orders/a/events")
  assert.equal(options.headers.Authorization, "Bearer test")
  assert.equal(options.method, "GET")
})

test("mismatched order or premature end rejects the stream for fallback", async t => {
  delivery(t, [["b","PREPARING"]])
  const signal = new AbortController().signal
  await assert.rejects(streamOrder("test", "a", signal, assert.fail), /Unexpected/)
  await assert.rejects(streamOrder("test", "b", signal, () => {}), /Unexpected/)
})

test("dictation produces a draft once and ignores late events after cancellation", () => {
  let mic
  class Recognition {
    start() { mic = this }
    abort() { this.onend() }
  }
  const messages = [], notes = []
  const begin = () => dictate({webkitSpeechRecognition: Recognition}, x => messages.push(x), x => notes.push(x))
  begin()
  assert.equal(mic.lang, "en-IN")
  const event = {results:[[{transcript:" yes "}]]}
  mic.onresult(event)
  mic.onend()
  const stop = begin()
  stop()
  mic.onresult(event)
  assert.deepEqual(messages, ["yes"])
  assert.match(notes[0], /Review/)
  assert.equal(notes.length, 2)
})

test("unsupported or denied speech leaves typing available", () => {
  const notes = []
  const finish = x => notes.push(x)
  dictate({}, assert.fail, finish)
  dictate({SpeechRecognition: class {start() { this.onerror() }}}, assert.fail, finish)
  speak("hello", finish)
  assert.match(notes[0], /unavailable/)
  assert.match(notes[1], /Type/)
  assert.match(notes[2], /unavailable/)
})

test("read aloud uses the selected reply and can be stopped", t => {
  t.after(() => { delete globalThis.window; delete globalThis.SpeechSynthesisUtterance })
  let spoken, cancelled = 0
  globalThis.window = {speechSynthesis: {speak: s => { spoken = s }, cancel: () => cancelled++}}
  globalThis.SpeechSynthesisUtterance = class {constructor(text) { this.text = text }}
  const stop = speak("Preview only", () => {})
  assert.equal(spoken.text, "Preview only")
  stop()
  assert.equal(cancelled, 1)
})
