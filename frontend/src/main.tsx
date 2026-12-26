import { createRoot } from "react-dom/client"
import "@fontsource-variable/dm-sans"
import "@fontsource-variable/fraunces"
import "@fontsource-variable/fraunces/wght-italic.css"
import App from "./App"
import "./style.css"

createRoot(document.getElementById("root")!).render(<App/>)
