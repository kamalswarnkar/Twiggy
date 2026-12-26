export const diets = {
  veg: "Vegetarian", jain: "Jain", eggetarian: "Eggetarian", nonveg: "Non-vegetarian",
}
export const cities = ["Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"]
export const allergens = ["dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut"]
export type Diet = keyof typeof diets
export type Profile = { city: string; diet: Diet; allergens: string[]; budget: number; address: string }
export const defaults: Profile = { city: cities[0], diet: "veg", allergens: [], budget: 500, address: "" }
export type Item = {
  dish_id: string; name: string; quantity: number; price: number; subtotal: number
  veg_type: string; spice_level: number; allergens: string[]
}
type Limits = {
  allergens: string[]; diet?: Diet; max_total?: number; budget_override?: number
  max_eta_minutes?: number; min_spice_level?: number; max_spice_level?: number; cuisine?: string
}
export type Cart = {
  items: Item[]; version: number; total: number; eta_minutes: number; constraints: Limits
  blocked_reason: string | null; requires_extra_approval: boolean
}
export type Order = {
  order_id: string; items: Item[]; status: string; total: number; eta_minutes: number
  placed_at: string; timeline: string[]
}
export type Step = {name: string; ok?: boolean}
export type Message = {role: "assistant" | "user"; content: string; steps?: Step[]; options?: Item[]}
export type Turn = {turn_id: string; stage: string}
export type Approval = Turn & {preview?: Cart & {expires_at: string}}
type Events = {
  cart_updated: Cart; preview_ready: NonNullable<Approval["preview"]>; options: {items: Item[]}
  tool_start: Step; tool_end: Step; error: {message: string; code: string}
  text_delta: {text: string}; done: Turn; order_placed: Order; status_update: Order
}
type ChatEvent = { [K in keyof Events]: {event: K; data: Events[K]} }[keyof Events]

export const money = (value: number) => "₹" + value.toLocaleString("en-IN")
export const readable = (text: string) => text.toLowerCase().replaceAll("_", " ")
export const problem = (e: unknown) => e instanceof Error ? e.message : "Something went wrong."

export class ApiError extends Error {
  readonly status: number
  constructor(message: string, status: number) { super(message); this.status = status }
}

async function request(token: string, path: string, method: string, body?: unknown, signal?: AbortSignal) {
  const result = await fetch("/api/" + path, {
    method, headers: {
      ...(token && {Authorization: "Bearer " + token}),
      ...(body === undefined ? {} : {"Content-Type": "application/json"}),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
    cache: "no-store", signal: signal ?? AbortSignal.timeout(path === "chat" && method === "POST" ? 110000 : 15000),
  })
  if (!result.ok) {
    const error = await result.json().catch(() => ({}))
    const message = error.fields?.length ? "Please check " + error.fields.join(", ") + "." : error.message
    throw new ApiError(message || "Unable to connect to Twiggy. Please try again.", result.status)
  }
  return result
}

export async function api<T>(token: string, path: string, method = "GET", body?: unknown): Promise<T> {
  return (await request(token, path, method, body)).json()
}

export async function streamChat(token: string, message: string, reply_to: string | undefined,
                                 onEvent: (event: ChatEvent) => void) {
  const result = await request(token, "chat", "POST", {message, reply_to})
  await readEvents(result, onEvent)
}

export async function streamOrder(token: string, id: string, signal: AbortSignal, update: (o: Order) => void) {
  const response = await request(token, "orders/" + id + "/events", "GET", undefined,
    AbortSignal.any([signal, AbortSignal.timeout(75000)]))
  let finished = false
  await readEvents(response, event => {
    if (event.event === "done" && finished) return
    if (event.event !== "status_update" || event.data.order_id !== id || finished)
      throw new Error("Unexpected delivery update")
    finished = ["DELIVERED", "CANCELLED"].includes(event.data.status)
    update(event.data)
  })
}

// An SSE frame can span network chunks, including in the middle of a UTF-8 character.
async function readEvents(result: Response, onEvent: (event: ChatEvent) => void) {
  if (!result.body || !result.headers.get("content-type")?.includes("text/event-stream"))
    throw new Error("Chat is unavailable.")
  const reader = result.body.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = ""
  try {
    while (true) {
      const {value, done} = await reader.read()
      if (done) throw new Error("Chat interrupted. Check your cart and orders before retrying.")
      buffer += value
      const blocks = buffer.split(/\r?\n\r?\n/)
      buffer = blocks.pop()!
      for (const block of blocks) {
        const lines = block.split(/\r?\n/)
        const event = lines.find(line => line.startsWith("event:"))?.slice(6).trim()
        const data = lines.filter(line => line.startsWith("data:")).map(line => line.slice(5)).join("\n")
        if (!event || !data) continue
        onEvent({event, data: JSON.parse(data)} as ChatEvent)
        if (event === "done") return
      }
    }
  } finally {
    await reader.cancel().catch(() => {})
    reader.releaseLock()
  }
}
