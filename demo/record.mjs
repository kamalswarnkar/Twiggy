// Records a 1080p walkthrough of the local app and converts it to demo.mp4.
// Needs the backend on :8000, Vite on :5173, Chrome and FFmpeg on PATH.
import { spawnSync } from "node:child_process"
import { randomUUID } from "node:crypto"
import { fileURLToPath } from "node:url"
import { chromium } from "playwright"

const APP = process.env.APP_URL || "http://127.0.0.1:5173"
const PAUSE = 1500
const file = name => fileURLToPath(new URL(name, import.meta.url))
const size = { width: 1920, height: 1080 }
// A throwaway local account. The password is never printed.
const email = `demo-${Date.now()}@example.com`, password = randomUUID()

function overlay() {
  addEventListener("DOMContentLoaded", () => {
    const layer = document.createElement("div")
    layer.popover = "manual"
    layer.innerHTML = `<style>
      #demo { position: fixed; inset: 0; width: 100vw; height: 100vh; max-width: none; max-height: none; margin: 0; padding: 0; border: 0;
        background: none; pointer-events: none; overflow: hidden }
      #demo svg { position: absolute; left: -4px; top: -3px; width: 38px; height: 38px; filter: drop-shadow(0 2px 3px #0007) }
      #demo i { position: absolute; width: 56px; height: 56px; margin: -28px; border-radius: 50%; background: #ff744c88;
        border: 3px solid #ff744c; animation: demo .6s ease-out forwards }
      #demo p { position: absolute; top: 18px; left: 50.5%; transform: translateX(-50%); margin: 0; padding: 11px 24px;
        border-radius: 30px; background: #143d32; color: #ccf477; font: 650 20px "DM Sans Variable", sans-serif; white-space: nowrap }
      #demo p:empty { display: none }
      @keyframes demo { from { transform: scale(.2) } to { transform: scale(1.3); opacity: 0 } }</style>
      <p></p><svg viewBox="0 0 24 24"><path d="M3 2l7 19 2.6-7.4L20 11z" fill="#111" stroke="#fff" stroke-width="1.6" stroke-linejoin="round"/></svg>`
    layer.id = "demo"
    document.body.append(layer)
    layer.showPopover()
    // Dialogs open above everything, so put the cursor back on top.
    new MutationObserver(list => {
      if (list.some(m => m.target.nodeName === "DIALOG" && m.target.open)) { layer.hidePopover(); layer.showPopover() }
    }).observe(document.body, { subtree: true, attributeFilter: ["open"] })
    const arrow = layer.querySelector("svg")
    addEventListener("mousemove", e => { arrow.style.transform = `translate(${e.clientX}px,${e.clientY}px)` }, true)
    addEventListener("mousedown", e => {
      const ring = document.createElement("i")
      ring.style.left = e.clientX + "px"; ring.style.top = e.clientY + "px"
      layer.append(ring); setTimeout(() => ring.remove(), 600)
    }, true)
    window.demoCaption = text => { layer.querySelector("p").textContent = text }
  })
}

const browser = await chromium.launch({ channel: "chrome" })
const page = await browser.newPage({ viewport: size })
page.setDefaultTimeout(20000)
await page.addInitScript(overlay)

const button = (name, scope = page) => scope.getByRole("button", { name, exact: typeof name === "string" })
const dialog = page.getByRole("dialog")
const aside = page.locator("aside")
const wait = ms => page.waitForTimeout(ms)
async function caption(text) {
  console.log("•", text)
  await page.evaluate(t => window.demoCaption(t), text)
  await wait(900)
}
async function point(target) {
  await target.waitFor()
  await target.scrollIntoViewIfNeeded()
  const box = await target.boundingBox()
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2, { steps: 30 })
}
async function click(target) {
  await point(target)
  await target.click({ trial: true }) // visible, enabled and not covered
  await page.mouse.down(); await page.mouse.up()
  await wait(PAUSE)
}
async function type(target, text) {
  await click(target)
  await target.fill("")
  await target.pressSequentially(text, { delay: 32 })
}
async function idle() {
  await page.locator(".preferences:enabled").waitFor({ timeout: 120000 })
}
async function expectReply(pattern) {
  await idle()
  const text = await page.locator(".reply").last().innerText()
  if (!pattern.test(text)) throw new Error(`Expected ${pattern}, got: ${text}`)
  await wait(2200)
}
async function submit(pattern) {
  await click(button("Send message"))
  await expectReply(pattern)
}
async function say(text, pattern) {
  await type(page.getByLabel("Message Genie"), text)
  await submit(pattern)
}
async function answer(name, pattern) {
  await click(button(name))
  await expectReply(pattern)
}
const quantity = n => aside.locator(".counter").filter({ hasText: String(n) }).waitFor()
const closeDialog = () => click(button("Close", dialog))

let failed
await page.goto(APP)
await page.evaluate(() => document.fonts.ready)
await page.mouse.move(960, 420)
await page.screencast.start({ path: file("raw.webm"), size, quality: 95, fps: 30 })
try {
  await caption("Twiggy Genie · simulated food ordering")
  await wait(1200)

  await caption("Set preferences before signing up")
  await click(button("Preferences"))
  await point(dialog.getByLabel("City")); await dialog.getByLabel("City").selectOption("Bengaluru"); await wait(700)
  await point(dialog.getByLabel("Diet")); await dialog.getByLabel("Diet").selectOption("nonveg"); await wait(700)
  await click(button("shellfish", dialog))
  await click(button("Save preferences", dialog))

  await caption("Pick a suggestion, then create an account")
  await click(button(/Spicy & quick/))
  await click(button("Send message"))
  await type(dialog.getByLabel("Email"), email)
  await type(dialog.getByLabel("Password"), password)
  await type(dialog.getByLabel("Delivery address"), "12 Sample Street")
  await click(button("Create account", dialog))

  await caption("Genie finds a dish within every limit")
  await submit(/Place this simulated order/)
  await caption("See the MCP tools it called")
  await click(page.locator(".trace summary").last())
  await wait(1500)
  await click(page.locator(".trace summary").last())

  await caption("Change the quantity by chat")
  await say("make it two", /2 ×/)
  await caption("Nothing is ordered until you confirm")
  await answer("Confirm order", /placed/)

  await caption("Follow the delivery live")
  await click(page.locator(".tracking"))
  await wait(2500)
  await closeDialog()

  await caption("Vague request: Genie asks first")
  await say("Something nice", /What kind of dish/)

  await caption("Allergy stated in chat: only safe dishes offered")
  await say("Order a vada pav and no peanuts", /No exact match/)
  await answer("No thanks", /stopped/)
  await caption("Unclear allergy wording: Genie asks")
  await say("Order a dosa, peanuts make me sick", /You mentioned peanuts/)

  await caption("Dictate a message or hear replies aloud")
  await point(button("Dictate a message")); await wait(1500)
  await click(button("Read aloud"))
  if (await button("Stop reading").isVisible()) await click(button("Stop reading"))

  await caption("Edit the cart with buttons")
  await say("clear cart", /cleared/)
  await say("Order pav bhaji", /Place this simulated order/)
  await click(button(/^Increase/, aside)); await quantity(2)
  await click(button(/^Decrease/, aside)); await quantity(1)

  await caption("Swap a dish by chat")
  await say("swap it for a masala dosa", /Masala Dosa/)

  await caption("Over budget or over ₹2,000: separate approvals")
  await say("make it ten", /budget/i)
  await answer("Approve new budget", /2,000|amount/i)
  await answer("Approve amount", /Place this simulated order/)
  await answer("Confirm order", /placed/)
  await caption("Cancel before the kitchen starts")
  await click(page.locator(".tracking"))
  await click(button("Cancel order", dialog))
  await click(button("Confirm cancellation", dialog))
  await dialog.getByText(/cancelled/i).first().waitFor()
  await wait(1200)
  await closeDialog()

  await caption("Order in Hinglish")
  await say("Mujhe kuch teekha veg chahiye, 300 rupaye ke andar, 30 minute mein, bina moongfali", /Aapke liye/)

  await caption("New profile allergy blocks an unsafe cart")
  await click(button("Profile"))
  await click(button("gluten", dialog))
  await click(button("dairy", dialog))
  await click(button("Save preferences", dialog))
  await aside.getByText(/Cart blocked/).waitFor()
  await point(aside.getByText(/Cart blocked/)); await wait(1800)
  await click(button("Clear cart and limits", aside)); await idle()
  await click(button("Profile"))
  await click(button("gluten", dialog))
  await click(button("dairy", dialog))
  await click(button("Save preferences", dialog))

  await caption("Favourites from delivered orders")
  await click(button("Show my favourites"))
  await submit(/From your delivered orders/)
  await click(page.locator(".choice").first())
  await expectReply(/Place this simulated order/)

  await caption("Several items: Genie asks which one")
  await say("Order vada pav", /Vada Pav.*Pav Bhaji/)
  await say("make it two", /Which item should I change/)
  await say("the first one", /2 × Vada Pav/)
  await say("remove one pav bhaji", /updated\. 2 × Vada Pav[^,]*\(₹\d+\)\. Total/)

  await caption("Order history")
  await click(button("Orders"))
  await wait(2000)
  await closeDialog()

  await caption("Sign out and back in: everything is saved")
  await click(button("Profile"))
  await click(button("Sign out", dialog))
  await click(button("Sign in"))
  await type(dialog.getByLabel("Email"), email)
  await type(dialog.getByLabel("Password"), password)
  await click(button("Sign in", dialog))
  await page.locator(".messages").waitFor()
  await caption("Twiggy Genie · simulated orders, no real payments")
  await wait(2500)
} catch (e) {
  failed = e
  await page.screenshot({ path: file("failed.png") })
}
await page.screencast.stop()
await browser.close()
if (failed) throw failed

const ffmpeg = spawnSync("ffmpeg", ["-y", "-loglevel", "error", "-i", file("raw.webm"), "-an",
  "-c:v", "libx264", "-crf", "18", "-preset", "slow", "-pix_fmt", "yuv420p", "-r", "30",
  "-movflags", "+faststart", file("demo.mp4")], { stdio: "inherit" })
if (ffmpeg.status) throw new Error("FFmpeg failed")
console.log("Saved demo.mp4")
