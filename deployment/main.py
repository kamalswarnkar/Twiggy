"""Single-origin Vercel entry point. The CDN serves the compiled UI under public/."""
import os

# Trust only the configured production alias, never a request's forwarded host.
host = os.environ["VERCEL_PROJECT_PRODUCTION_URL"]
origin = "https://" + host
os.environ["MCP_ALLOWED_HOSTS"] = host + "," + host + ":443"
os.environ["MCP_ALLOWED_ORIGINS"] = origin
os.environ["MCP_BASE_URL"] = origin + "/mcp"
# Vercel overwrites this header with the visitor's address, so rate limits are per visitor.
os.environ["CLIENT_IP_HEADER"] = "x-real-ip"

# The UI and API share one origin, so no CORS headers are needed.
from twiggy.main import app
