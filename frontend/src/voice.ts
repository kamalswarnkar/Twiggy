// Browser recognition support varies. Keep transcripts as editable drafts.
type Recognition = {
  lang: string
  onresult: (event: {results: ArrayLike<ArrayLike<{transcript: string}>>}) => void
  onerror: () => void
  onend: () => void
  start: () => void
  abort: () => void
}
type VoiceBrowser = {
  SpeechRecognition?: new () => Recognition
  webkitSpeechRecognition?: new () => Recognition
}

export function dictate(browser: VoiceBrowser, receive: (text: string) => void, finish: (error: string) => void) {
  const Recognizer = browser.SpeechRecognition ?? browser.webkitSpeechRecognition
  let active = true
  let mic: Recognition | undefined
  function end(message: string) {
    if (!active) return
    active = false
    finish(message)
  }
  try {
    if (!Recognizer) throw new Error()
    mic = new Recognizer()
    mic.lang = "en-IN"
    mic.onresult = event => {
      const text = event.results[0]?.[0]?.transcript.trim()
      if (active && text) {
        end("Review your draft before sending.")
        receive(text)
      }
    }
    mic.onerror = () => end("Couldn’t use the microphone. Type your message instead.")
    mic.onend = () => end("No speech detected. Try again or type.")
    mic.start()
  } catch {
    end("Dictation is unavailable here. Type your message instead.")
  }
  return () => {
    if (!active) return
    end("")
    mic?.abort()
  }
}

export function speak(text: string, finish: (error: string) => void) {
  let active = true
  function end(message: string) {
    if (!active) return
    active = false
    finish(message)
  }
  try {
    const speech = new SpeechSynthesisUtterance(text)
    speech.lang = "en-IN"
    speech.onend = () => end("")
    speech.onerror = () => end("Read aloud is unavailable here.")
    window.speechSynthesis.speak(speech)
  } catch {
    end("Read aloud is unavailable here.")
  }
  return () => {
    if (!active) return
    end("")
    window.speechSynthesis.cancel()
  }
}
