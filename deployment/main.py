"""Single-origin Vercel entry point. The CDN serves the compiled UI under public/."""
import os

from fastapi.middleware.cors import CORSMiddleware

# Trust only the configured production alias, never a request's forwarded host.
host = os.environ["VERCEL_PROJECT_PRODUCTION_URL"]
origin = "https://" + host
os.environ["MCP_ALLOWED_HOSTS"] = host + "," + host + ":443"
os.environ["MCP_ALLOWED_ORIGINS"] = origin
os.environ["MCP_BASE_URL"] = origin + "/mcp"

from twiggy.main import app

app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin],
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type", "Mcp-Protocol-Version", "Mcp-Session-Id"],
)
