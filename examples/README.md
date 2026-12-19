# Examples

Small, working examples for the step from "it runs" to "I use it". Each
folder has a README with the commands and what you should see. No example
contains a secret: the snippets leave keys empty, and the scripts read tokens
from the environment. All data in them is fictional.

| Folder | What | Tested |
|---|---|---|
| [`api/`](api/) | Create an incident, upload a log, investigate and print the cited report, from a script: Python (standard library), PowerShell, bash (curl + jq) | CI runs the Python and bash scripts against Docker Compose |
| [`llm-providers/`](llm-providers/) | `.env` snippets for Groq, Gemini and a local Ollama (model and embedder), and the thresholds to re-tune | Validated as settings in the tests; the real providers need your own key or Ollama |
| [`mcp-clients/`](mcp-clients/) | Connect Claude Code, Claude Desktop or the MCP Inspector to Incident Intelligence's MCP server, over HTTP with a token or over stdio | CI calls the HTTP server with a token; the stdio config was started as written |
| [`monitoring/`](monitoring/) | A Prometheus scrape config for `/api/metrics`, JSON logs, and LangSmith tracing | Prometheus scraped Incident Intelligence with it (target UP) |
| [`redaction/`](redaction/) | Custom redaction rules for your own identifiers, and a script that shows what they do | The tests redact the sample with the rules |

Everything assumes Incident Intelligence runs with Docker Compose on the default ports
([quick start](../README.md#quick-start)). If you changed a port in `.env`,
use yours.
