import { useEffect, useRef, useState } from "react"
import { ArrowUp, ArrowUpRight, ChevronDown, CircleCheck, CircleX, Clock3, Flame, Leaf,
  LoaderCircle, MapPin, Mic, ReceiptText, ShoppingBag, SlidersHorizontal, Sparkles, Square, UserRound, Volume2 } from "lucide-react"
import { Account, Modal, type Mode } from "./Account"
import { Basket, Delivery, Orders, Approve, active } from "./Shopping"
import { dictate, speak } from "./voice"
import { api, ApiError, defaults, diets, money, problem, readable, streamChat, streamOrder,
  type Approval, type Cart, type Message, type Order, type Profile, type Step } from "./api"

const prompts = [
  {icon: Flame, title: "Spicy & quick", hint: "Veg, under ₹300 in 30 min", text: "Order something spicy and vegetarian under ₹300 in 30 minutes, no peanuts"},
  {icon: Leaf, title: "A light lunch", hint: "Jain, without gluten", text: "Find a light Jain lunch without gluten"},
  {icon: Clock3, title: "Dinner for two", hint: "Biryani under ₹500", text: "Order biryani for two under ₹500"},
]
const titles: Record<string,string> = {
  get_favourites: "Checking past orders against your limits",
  view_cart: "Checking your cart", search_restaurants: "Searching restaurants",
  add_to_cart: "Adding to cart", preview_order: "Checking order details", place_order: "Placing order",
  replace_cart_item: "Swapping dishes", update_cart_item: "Updating quantity", track_order: "Tracking order",
  cancel_order: "Cancelling order", set_order_constraints: "Updating order limits", clear_cart: "Clearing cart",
}

function Trace({steps}: {steps: Step[]}) {
  const last = steps[steps.length-1]
  const running = last.ok === undefined
  return <details className="trace">
    <summary>{running ? <LoaderCircle size={15} className="spin"/> : <Sparkles size={15}/>}
      {running ? titles[last.name] || readable(last.name) : steps.length === 1 ? "1 tool call" : steps.length + " tool calls"} <ChevronDown size={14}/></summary>
    {steps.map((step,i) => <div key={i} className="row">
      {step.ok === undefined ? <LoaderCircle className="spin" size={15}/> : step.ok ? <CircleCheck size={15}/> : <CircleX size={15}/>}
      {step.name}</div>)}
  </details>
}

const sessionKey = "twiggy.session"
export default function App() {
  const [token, setToken] = useState(() => sessionStorage.getItem(sessionKey) || "")
  function session(next: string) {
    if (next) sessionStorage.setItem(sessionKey, next)
    else sessionStorage.removeItem(sessionKey)
    setToken(next)
  }
  const [draft, setDraft] = useState("")
  return <Workspace key={token ? "signed" : "visitor"} token={token}
    authenticate={session} draft={draft} setDraft={setDraft}/>
}

type Props = { token: string; authenticate: (token: string) => void; draft: string; setDraft: (s: string) => void }

function Workspace({token, authenticate, draft, setDraft}: Props) {
  const [modal, setModal] = useState<Mode | "cart" | "orders" | null>(null)
  const [profile, setProfile] = useState(defaults)
  const [cart, setCart] = useState<Cart>()
  const [orders, setOrders] = useState<Order[]>([])
  const [messages, setMessages] = useState<Message[]>([])
  const [approval, setApproval] = useState<Approval>()
  const [loading, setLoading] = useState(!!token)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const [retry, setRetry] = useState("")
  const [trackingError, setTrackingError] = useState(false)
  const [voice, setVoice] = useState<"listen" | "read" | null>(null)
  const [voiceNote, setVoiceNote] = useState("")
  const stopVoice = useRef<() => void>(() => {})
  useEffect(() => () => stopVoice.current(), [modal, busy])
  function toggleVoice(text?: string) {
    if (voice) { stopVoice.current(); return }
    setVoiceNote("")
    setVoice(text ? "read" : "listen")
    const finish = (message: string) => { setVoice(null); setVoiceNote(message) }
    stopVoice.current = text ? speak(text, finish) : dictate(window as Parameters<typeof dictate>[0],
      transcript => {
        const next = [draft.trim(), transcript].filter(Boolean).join(" ")
        if (next.length > 1500) setVoiceNote("Dictation was too long. Your draft is unchanged.")
        else choose(next)
      }, finish)
  }
  const locked = useRef(false)
  const input = useRef<HTMLTextAreaElement>(null)
  const scroll = useRef<HTMLDivElement>(null)
  const started = messages.length > 0
  const totalItems = cart?.items.reduce((n,i) => n + i.quantity, 0) || 0
  const inFlight = orders.filter(active)
  const live = inFlight[0]
  const recent = live ?? orders[0]
  const close = () => setModal(null)
  function logout() { setDraft(""); authenticate("") }
  function report(e: unknown) {
    if (e instanceof ApiError && e.status === 401) { logout(); return }
    setError(problem(e))
  }
  async function load() {
    setLoading(true)
    setError("")
    try {
      const [prefs, basket, records, history] = await Promise.all([
        api<Profile>(token,"profile"), api<Cart>(token,"cart"),
        api<Order[]>(token,"orders"), api<{messages: Message[]}>(token,"chat"),
      ])
      setProfile(prefs); setCart(basket); setOrders(records); setMessages(history.messages)
    } catch (e) { report(e) }
    finally { setLoading(false) }
  }
  useEffect(() => { if (token) void load() }, [token])
  useEffect(() => {
    if (!token || (!live && modal !== "orders" && !trackingError)) return
    const controller = new AbortController()
    const {signal} = controller
    let timer: number
    function failed(e: unknown) {
      if (signal.aborted) return
      if (e instanceof ApiError && e.status === 401) logout()
      else setTrackingError(true)
    }
    async function poll() {
      try {
        const data = await api<Order[]>(token, "orders")
        if (!signal.aborted) { setOrders(data); setTrackingError(false) }
      } catch (e) { failed(e) }
      if (!signal.aborted) timer = window.setTimeout(poll, 2500)
    }
    if (live && inFlight.length === 1 && !trackingError && modal !== "orders") {
      void streamOrder(token, live.order_id, signal, update => {
        if (!signal.aborted) setOrders(list => list.map(o =>
          o.order_id === update.order_id && active(o) && update.timeline.length >= o.timeline.length ? update : o))
      }).catch(failed)
    } else if (!busy) {
      timer = window.setTimeout(poll, trackingError ? 2500 : 0)
    }
    return () => { controller.abort(); clearTimeout(timer) }
  }, [token, live?.order_id, inFlight.length, modal, busy, trackingError])
  useEffect(() => {
    if (scroll.current) scroll.current.scrollTop = scroll.current.scrollHeight
  }, [messages, approval, error])

  function choose(text: string) {
    stopVoice.current()
    setDraft(text)
    setRetry("")
    input.current?.focus()
  }
  function open(section: "cart" | "orders") {
    setError("")
    setModal(token ? section : "login")
  }
  async function save(prefs: Profile) {
    if (!token) { setProfile(prefs); return }
    const result = await api<Profile & {cart: Cart}>(token, "profile", "PATCH", prefs)
    setApproval(undefined)
    setProfile(result); setCart(result.cart)
  }
  async function action(fn: () => Promise<void>) {
    if (locked.current) return
    locked.current = true
    setBusy(true); setError(""); setRetry("")
    try { await fn() }
    catch (e) { report(e) }
    finally { locked.current = false; setBusy(false) }
  }
  async function refresh() {
    const [c, o] = await Promise.all([api<Cart>(token, "cart"), api<Order[]>(token, "orders")])
    setCart(c); setOrders(o)
    setApproval(a => a?.preview && a.preview.version !== c.version ? undefined : a)
  }
  function editCart(id?: string, quantity?: number) {
    void action(async () => {
      setApproval(undefined)
      const data = id ? await api<Cart>(token, "cart/items/" + id, "PATCH",
        {quantity, expected_version: cart?.version}) : await api<Cart>(token, "cart", "DELETE")
      setCart(data)
    })
  }
  function cancel(id: string) {
    void action(async () => {
      try { await api(token,"orders/" + id + "/cancel","POST") }
      finally { await refresh() }
    })
  }
  function send(value: string, replyTo?: string) {
    const text = value.trim()
    if (!text || loading || locked.current || voice === "listen") return
    setVoiceNote("")
    if (!token) { setDraft(text); setModal("signup"); return }
    close()
    void action(async () => {
      setApproval(undefined); setDraft("")
      const past: Message[] = [...messages, {role: "user", content: text}]
      const reply: Message = {role: "assistant", content: ""}
      const steps: Step[] = []
      const render = () => setMessages([...past, {...reply, steps: [...steps]}])
      let preview: Approval["preview"]
      let failure = ""
      let received = false
      render()
      try {
        await streamChat(token, text, replyTo, event => {
          switch (event.event) {
            case "tool_start": steps.push(event.data); break
            case "tool_end": steps[steps.length-1] = event.data; break
            case "cart_updated": if (event.data.version != null) setCart(event.data); break
            case "preview_ready": preview = event.data; break
            case "options": reply.options = event.data.items; break
            case "text_delta": reply.content += event.data.text; break
            case "order_placed": case "status_update":
              setOrders(list => [event.data, ...list.filter(o => o.order_id !== event.data.order_id)])
              break
            case "error":
              failure = event.data.message
              if (["PROVIDER_UNAVAILABLE","RATE_LIMITED","BAD_TOOL_CALL"].includes(event.data.code))
                setRetry(text)
              break
            case "done":
              received = true
              if (failure) reply.content ||= failure
              else if (event.data.turn_id) setApproval({...event.data, preview})
              break
          }
          render()
        })
      } finally {
        if (!received) {
          steps.forEach(step => { if (step.ok === undefined) step.ok = false })
          reply.content ||= "I couldn't verify the result. Check your cart and orders."
          render()
        }
        await refresh()
      }
    })
  }
  const prefs = () => setModal(token ? "profile" : "preferences")
  const basket = cart && <Basket cart={cart} profile={profile} busy={busy} change={editCart}
    clear={() => editCart()} reviewing={!!approval?.preview}
    preview={() => {
      close()
      if (!approval?.preview) send("Preview")
      else if (scroll.current) scroll.current.scrollTop = scroll.current.scrollHeight
    }}/>
  const notice = error && <div className="alert" role="alert">{error}
    {token && <button className="link" onClick={() => cart ? void refresh().then(() => setError("")).catch(report) : void load()}>Reload data</button>}
  </div>
  const composer = <form className="composer" onSubmit={e => { e.preventDefault(); send(draft) }}>
    <textarea ref={input} maxLength={1500} aria-label="Message Genie" placeholder={started ? "Ask Genie or change your order…" : "I’m craving something spicy under ₹300…"}
      value={draft} readOnly={voice === "listen"} onChange={e => { setDraft(e.target.value); setVoiceNote("") }}
      onKeyDown={e => {
        if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send(draft) }
      }}/>
    <div className="row spread">
      <button type="button" className="preferences" disabled={busy} onClick={prefs}><SlidersHorizontal size={16}/>
        {token ? diets[profile.diet] + " · " + money(profile.budget) : "Preferences"}</button>
      <div className="row">
      <button className="voice" type="button" disabled={busy || voice === "read"} aria-pressed={voice === "listen"}
        onClick={() => toggleVoice()} aria-label={voice === "listen" ? "Stop dictation" : "Dictate a message"}
        title="Dictate in English (India). Your browser may use a speech service.">
        {voice === "listen" ? <Square size={17}/> : <Mic size={19}/>}</button>
      <button className="send" aria-label="Send message" disabled={!draft.trim() || busy || voice === "listen"}>
        {busy ? <LoaderCircle className="spin"/> : <ArrowUp size={24} strokeWidth={2.6}/>}</button>
      </div>
    </div>
    {(voice === "listen" || voiceNote) && <small role="status">{voice === "listen" ? "Listening…" : voiceNote}</small>}
  </form>

  return <>
    <header><nav>
      <div className="brand">twiggy<span>Genie<Sparkles size={15} fill="currentColor"/></span></div>
      <button className="city" disabled={busy} onClick={prefs}><MapPin size={18}/>{profile.city}<ChevronDown size={14}/></button>
      <div className="actions">
        <button onClick={() => open("orders")} aria-label="Orders"><ReceiptText size={19}/><span>Orders</span>{live && <i/>}</button>
        <button className="cartButton" onClick={() => open("cart")} aria-label={"Cart, " + totalItems + (totalItems === 1 ? " item" : " items")}><ShoppingBag size={18}/><span>Cart</span><b>{totalItems}</b></button>
        <button className="account" disabled={busy} aria-label={token ? "Profile" : "Sign in"} onClick={() => setModal(token ? "profile" : "login")}>
          <UserRound size={18}/><span>{token ? "Profile" : "Sign in"}</span></button>
      </div>
    </nav></header>
    {loading ? <main className="welcome"><LoaderCircle className="spin" aria-label="Loading"/></main> :
    token && !cart ? <main className="welcome">{notice}</main> :
    !started ? <main className="welcome">
      <div className="intro">
        <img className="mascot" src="/genie.svg" alt=""/>
        <h1>What are you <em>craving?</em></h1>
        <p>Tell Genie your taste, budget and delivery time.</p>
        {notice}{composer}
        <div className="suggestions">
          {prompts.map(({icon: Icon,title,hint,text}) => <button key={title} onClick={() => choose(text)}>
            <div className="row spread"><span><Icon size={21}/></span><ArrowUpRight size={18}/></div>
            <strong>{title}</strong><small>{hint}</small>
          </button>)}
        </div>
      </div>
      <footer>Simulated orders · No real payments or deliveries</footer>
    </main> : <main className="workspace">
      <div className="chat">
        {recent && <Delivery order={recent} open={() => open("orders")}/>}
        {trackingError && <small role="status">Reconnecting to orders…</small>}
        <div className="messages" ref={scroll} role="log" aria-label="Chat history">
          {messages.map((m, i) => m.role === "user" ? <div key={i} className="user">{m.content}</div> :
            <div key={i} className="reply">
              <img src="/spark.svg" alt="Genie"/>
              <div>
                {m.steps?.length ? <Trace steps={m.steps}/> : null}
                {m.content ? <p>{m.content}</p> : busy && <span className="muted">Genie is working…</span>}
                {i === messages.length-1 && <>
                  {!busy && m.content && <button className="link" disabled={voice === "listen"}
                    onClick={() => toggleVoice(m.content)}><Volume2 size={15}/>{voice === "read" ? "Stop reading" : "Read aloud"}</button>}
                  {retry && <button className="link" onClick={() => choose(retry)}>Edit and retry</button>}
                  {approval?.stage === "OPTIONS" && m.options?.map((o,j) => <button key={o.dish_id} className="choice" disabled={busy}
                    onClick={() => send("Option " + (j+1), approval.turn_id)}>{o.name} · {money(o.price)}</button>)}
                  {approval && <Approve key={approval.turn_id} approval={approval} busy={busy}
                    send={s => send(s, approval.turn_id)}/>}
                </>}
              </div>
            </div>)}
        </div>
        {!modal && notice}
        {!approval?.preview && !busy && orders.some(o => o.status === "DELIVERED") &&
          <button className="usual" onClick={() => choose("Show my favourites")}>Show my favourites <ArrowUpRight size={14}/></button>}
        {composer}
        <footer>Simulated orders · Check your preview before confirming</footer>
      </div>
      <aside><h2>Your cart</h2>{basket}</aside>
    </main>}
    {modal && (modal === "cart" || modal === "orders" ?
      <Modal title={modal === "cart" ? "Your cart" : "Your orders"} close={close}>
        {notice}
        {modal === "orders" && trackingError && <small role="status">Reconnecting to orders…</small>}
        {modal === "cart" ? basket : <Orders orders={orders} cancel={cancel} busy={busy}/>}
      </Modal> :
      <Account mode={modal} token={token} profile={profile} close={close} logout={logout} save={save} authenticate={authenticate}/>)}
  </>
}
