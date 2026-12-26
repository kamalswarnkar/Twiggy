import { useEffect, useState } from "react"
import { createRoot } from "react-dom/client"
import "./style.css"

function App() {
  const [status, setStatus] = useState("Checking catalogue…")

  useEffect(() => {
    async function check() {
      try {
        const response = await fetch("/healthz", { signal: AbortSignal.timeout(8000) })
        if (!response.ok || (await response.json()).status !== "ok") throw new Error()
        setStatus("Catalogue ready")
      } catch {
        setStatus("Catalogue unavailable")
      }
    }
    void check()
  }, [])

  return (
    <main>
      <p>INDIA AI OPEN · ROUND 2</p>
      <h1>Twiggy Genie</h1>
      <div role="status">{status}</div>
    </main>
  )
}

createRoot(document.getElementById("root")!).render(<App />)
