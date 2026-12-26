import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react"
import { Check, LogOut, X } from "lucide-react"
import { api, allergens, cities, diets, problem, readable, type Profile } from "./api"

export function Modal({title, close, children}: {title: string; close: () => void; children: ReactNode}) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const dialog = ref.current!
    dialog.showModal()
    return () => dialog.close()
  }, [])
  return <dialog ref={ref} aria-label={title} onCancel={e => {e.preventDefault(); close()}}
    onClick={e => { if (e.target === ref.current) close() }}>
    <section className="sheet">
      <div className="row spread"><h2>{title}</h2>
        <button aria-label="Close" className="icon" onClick={close}><X/></button>
      </div>
      {children}
    </section>
  </dialog>
}

export type Mode = "login" | "signup" | "profile" | "preferences"

type Props = {
  mode: Mode; profile: Profile; token: string; close: () => void; logout: () => void
  save: (preferences: Profile) => Promise<void>; authenticate: (token: string) => void
}

export function Account({mode, profile, token, close, logout, save, authenticate}: Props) {
  const [page, setPage] = useState(mode)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const [values, set] = useState(profile)
  const login = page === "login"
  const signup = page === "signup"
  const title = login ? "Welcome back" : signup ? "Create account" : token ? "Your profile" : "Food preferences"

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    const form = new FormData(event.currentTarget)
    const prefs = {city: values.city, diet: values.diet, budget: Number(form.get("budget")),
      allergens: values.allergens, address: String(form.get("address") || "").trim()}
    setBusy(true)
    setError("")
    try {
      if (login || signup) {
        const credentials = {email: form.get("email"), password: form.get("password")}
        const auth = await api<{token: string}>("", "auth/" + page, "POST",
          login ? credentials : {...credentials, ...prefs})
        authenticate(auth.token)
      } else await save(prefs)
      close()
    } catch (e) { setError(problem(e)) }
    finally { setBusy(false) }
  }

  const switchTo = (next: Mode) => { setError(""); setPage(next) }
  return <Modal title={title} close={() => !busy && close()}>
    <form onSubmit={submit}>
      <fieldset disabled={busy}>
        {(login || signup) && <>
          <label>Email<input name="email" type="email" required autoComplete="email" placeholder="you@example.com"/></label>
          <label>Password<input name="password" type="password" required minLength={8} maxLength={256}
            placeholder="At least 8 characters" autoComplete={login ? "current-password" : "new-password"}/></label>
        </>}
        {!login && <>
          <div className="pair">
            <label>City<select value={values.city} onChange={e => set({...values, city: e.target.value, address: ""})}>
              {cities.map(city => <option key={city}>{city}</option>)}</select></label>
            <label>Budget (₹)<input name="budget" type="number" min="1" max="10000000" required
              value={values.budget || ""} onChange={e => set({...values, budget: Number(e.target.value)})}/></label>
          </div>
          <label>Delivery address<input name="address" maxLength={500} placeholder="Street, area or landmark"
            value={values.address} onChange={e => set({...values, address: e.target.value})}/></label>
          <label>Diet<select value={values.diet} onChange={e => set({...values, diet: e.target.value as Profile["diet"]})}>
            {Object.entries(diets).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select></label>
          <div><strong>Allergens to avoid</strong><div className="chips">
            {allergens.map(name => {
              const selected = values.allergens.includes(name)
              return <button key={name} type="button" aria-pressed={selected} onClick={() => set({...values,
                allergens: selected ? values.allergens.filter(a => a !== name) : [...values.allergens, name]})}>
                {selected && <Check size={14}/>}{readable(name)}</button>
            })}
          </div></div>
          <small>Checks use listed allergens only. Delivery times use the city centre. Use a sample address for this simulation.</small>
        </>}
        {error && <p className="alert" role="alert">{error}</p>}
        <button className="primary">{busy ? "Saving…" : login ? "Sign in" : signup ? title : "Save preferences"}</button>
        {(login || signup) && <button type="button" className="link" onClick={() => switchTo(login ? "signup" : "login")}>
          {login ? "New to Twiggy? Create account" : "Already registered? Sign in"}</button>}
        {token && <button type="button" className="link" onClick={logout}><LogOut size={16}/> Sign out</button>}
      </fieldset>
    </form>
  </Modal>
}
