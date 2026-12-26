import { defineConfig, loadEnv } from "vite"

export default defineConfig(({ mode }) => {
  const target = loadEnv(mode, ".", "TWIGGY_").TWIGGY_API_ORIGIN || "http://127.0.0.1:8000"
  const proxy = { "/api": target, "/healthz": target }
  return { server: { proxy }, preview: { proxy } }
})
