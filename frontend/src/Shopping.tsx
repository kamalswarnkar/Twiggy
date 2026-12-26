import { useEffect, useState } from "react"
import { Check, Clock3, Minus, Plus, ShoppingBag, Trash2, Truck } from "lucide-react"
import { diets, money, readable, type Approval, type Cart, type Order, type Profile } from "./api"

type CartProps = {
  cart: Cart; profile: Profile; busy: boolean; reviewing: boolean
  change: (id: string, quantity: number) => void; preview: () => void; clear: () => void
}

export function Basket({cart, profile, busy, reviewing, change, preview, clear}: CartProps) {
  const limits = cart.constraints
  const cap = Math.min(limits.max_total ?? Infinity, limits.budget_override ?? profile.budget)
  const tags = [
    ...new Set([diets[profile.diet], limits.diet && diets[limits.diet]]),
    ...Array.from(new Set([...profile.allergens, ...limits.allergens]), x => "No " + readable(x)),
    money(cap) + " limit", limits.max_eta_minutes && limits.max_eta_minutes + " min max",
    limits.min_spice_level != null && "Spice ≥ " + limits.min_spice_level,
    limits.max_spice_level != null && "Spice ≤ " + limits.max_spice_level, limits.cuisine,
  ].filter(Boolean)
  return <div className="basket">
    <div className="tags">{tags.map(t => <span key={String(t)}>{t}</span>)}</div>
    {!cart.items.length && <div className="empty"><ShoppingBag size={36}/><h3>Your cart is empty</h3>
      <p>Ask Genie to find your next meal.</p></div>}
    {cart.items.map(item => <article key={item.dish_id}>
      <div className="row spread"><strong>{item.name}</strong><b>{money(item.subtotal)}</b></div>
      <small>{readable(item.veg_type)} · Spice {item.spice_level}/5 · {money(item.price)} each</small>
      <div className="counter">
        <button disabled={busy} aria-label={"Decrease " + item.name} onClick={() => change(item.dish_id, item.quantity-1)}>
          {item.quantity === 1 ? <Trash2 size={15}/> : <Minus size={16}/>}</button>{item.quantity}
        <button disabled={busy || item.quantity >= 100} aria-label={"Increase " + item.name} onClick={() => change(item.dish_id, item.quantity+1)}><Plus size={16}/></button>
      </div>
    </article>)}
    {cart.items.length > 0 && <>
      <div className="row spread"><b>Total</b><h3>{money(cart.total)}</h3></div>
      <div className="row muted"><Clock3 size={17}/> {cart.eta_minutes} min estimated delivery</div>
      {cart.blocked_reason && <p role="alert" className="alert">Cart blocked · {readable(cart.blocked_reason)}. Remove conflicting items.</p>}
      {cart.requires_extra_approval && <p>Orders above ₹2,000 require a separate amount approval.</p>}
      <button className="primary" disabled={busy || !!cart.blocked_reason} onClick={preview}>
        {reviewing ? "View preview" : "Preview order"}</button>
    </>}
    {(cart.items.length > 0 || Object.values(limits).some(v => Array.isArray(v) ? v.length : v != null && typeof v !== "boolean")) &&
      <button className="link" disabled={busy} onClick={clear}>Clear cart and limits</button>}
  </div>
}

export function Approve({approval, send, busy}: {
  approval: Approval; send: (message: string) => void; busy: boolean
}) {
  const [expired, setExpired] = useState(false)
  const {stage, preview} = approval
  useEffect(() => {
    if (!preview) return
    const timer = window.setTimeout(() => setExpired(true), Date.parse(preview.expires_at) - Date.now())
    return () => clearTimeout(timer)
  }, [preview])
  const label: Record<string,string> = {
    FINAL: "Confirm order", HIGH_VALUE: "Approve amount", BUDGET: "Approve new budget",
    CANCEL: "Confirm cancellation", ALTERNATIVE: "Use alternative",
  }
  if (!label[stage]) return null
  if (expired) return <button className="link" disabled={busy} onClick={() => send("Preview")}>Preview expired · Refresh</button>
  return <section className="approval">
    {preview && <>
      <div className="row spread"><b>Order preview</b><span>{preview.eta_minutes} min</span></div>
      {preview.items.map(i => <div className="row spread" key={i.dish_id}><span>{i.quantity} × {i.name}</span>{money(i.subtotal)}</div>)}
      <div className="row spread"><strong>Total</strong><strong>{money(preview.total)}</strong></div>
      <small>{stage === "HIGH_VALUE" ? "Above ₹2,000. Final confirmation follows this step." : "Simulated order · No payment will be taken."}</small>
    </>}
    <div className="row"><button className="primary" disabled={busy} onClick={() => send("yes")}>{label[stage]}</button>
      <button className="link" disabled={busy} onClick={() => send("no")}>No thanks</button></div>
  </section>
}

const stages = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
export const active = (order: Order) => stages.slice(0,4).includes(order.status)

export function Delivery({order, open}: {order: Order; open: () => void}) {
  const stopped = order.status === "CANCELLED"
  return <button className="tracking" type="button" onClick={open}>
    <Truck size={20}/>
    <span className="trackDetail">
      <span className="row spread"><span aria-live="polite">#{order.order_id.slice(0, 6)} · {readable(order.status)}</span>
        <span>View order ↗</span></span>
      {!stopped && <span className="progress" aria-hidden="true">
        {stages.map(s => <i key={s} className={order.timeline.includes(s) ? "complete" : ""}/>)}
      </span>}
    </span>
  </button>
}

export function Orders({orders, cancel, busy}: {orders: Order[]; cancel: (id: string) => void; busy: boolean}) {
  const [selected, setSelected] = useState("")
  if (!orders.length) return <div className="empty"><Truck size={40}/><h3>No orders yet</h3>
    <p>Confirmed orders and delivery updates will appear here.</p></div>
  return <div className="orders">
    <small>Simulated delivery progresses over 60 seconds.</small>
    {orders.map(o => <article key={o.order_id}>
      <div className="row spread"><b>#{o.order_id.slice(0,8)}</b><strong>{money(o.total)}</strong></div>
      <small>{new Date(o.placed_at).toLocaleString("en-IN")} · ETA {o.eta_minutes} min</small>
      <p>{o.items.map(i => i.quantity + " × " + i.name).join(", ")}</p>
      <ol>{(o.status === "CANCELLED" ? o.timeline : stages).map(s =>
        <li key={s} aria-current={o.status === s ? "step" : undefined} className={o.timeline.includes(s) ? "reached" : ""}>
          <span>{o.timeline.includes(s) && <Check size={12}/>}</span>{readable(s)}</li>)}</ol>
      {["PLACED","ACCEPTED"].includes(o.status) && (selected === o.order_id ?
        <div className="row"><button className="danger" disabled={busy} onClick={() => cancel(o.order_id)}>Confirm cancellation</button>
          <button className="link" onClick={() => setSelected("")}>Keep order</button></div> :
        <button className="danger" onClick={() => setSelected(o.order_id)}>Cancel order</button>)}
    </article>)}
  </div>
}
