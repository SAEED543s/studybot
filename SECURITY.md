# Security notes

What the site does to stay safe and stay up. No site can promise it is unhackable; these are the concrete measures and the known limits.

## Data
- Uploaded files are processed in memory. Only the generated study pack (JSON) is cached on the server, named by a hash of the
  upload. Cache files older than 30 days are deleted.
- Uploaded text is sent to the free AI providers that answer the request. Do not upload private or confidential material.
- Optional anonymous providers (LLM7, Pollinations) are OFF unless `ENABLE_KEYLESS_PROVIDERS=1`.
- Progress / usage tables live in SQLite on the host (lost on redeploy) or, if `DATABASE_URL` is set, in your own Postgres (e.g. Supabase).

## Secrets
- API keys live only in Streamlit Secrets / environment variables, never in the repo (`.gitignore` covers `secrets.toml`).
- Provider error text is passed through a redactor before it is shown, because some providers echo part of the key.
- Rotate any key that was ever pasted into a chat or an issue.

## Injection and XSS
- AI output is rendered as Markdown with HTML disabled. The only raw HTML on the page is static theme markup.
- The read-aloud widget embeds text as a JSON string with `<` escaped. PDF/HTML exports HTML-escape every value.
- Diagram text goes through Graphviz quoting; JSON from models is validated and bounded (`clean_diagram`, `clean_table`).
- Search results are treated as untrusted data; links shown to the user come from the search APIs, never from the model.
- Text inside an uploaded file may try to instruct the model. Every question must carry a verbatim quote from the file
  (checked in code) and MCQs are re-solved by a second model, so injected instructions cannot add facts silently.

## Abuse and load
- No daily limits by default: the site is meant to keep working for everyone. Optional caps exist (`VISITOR_DAILY_RUNS`,
  `GLOBAL_DAILY_RUNS`, `ASK_DAILY`; 0 = unlimited) if you ever need them.
- Many visitors can generate at once (`MAX_CONCURRENT_RUNS`, default 2000). The router limits how many provider calls are
  in flight (`ROUTER_MAX_INFLIGHT`, default 64) so everyone's work is shared fairly, and each generation uses fewer parallel
  calls as more people are active. A busy provider is skipped and the next model answers; if all are rate-limited the router
  waits up to `ROUTER_MAX_WAIT` seconds (default 100) before asking the visitor to retry.
- One generation at a time per browser session (not per IP, because campuses share IPs).
- Limits on pages, sections, audio minutes and upload size (100 MB); zip-bomb and decoded-size guards, image decompression
  limits, ffmpeg time limit.
- Providers that fail go on exponential cooldown; rejected keys disable the whole provider. `tests/test_load.py` runs
  1000 simultaneous visitors against rate-limited, dropping and garbage-returning providers with zero failures
  (fake providers answer instantly, so this tests the failover and scheduling logic, not real model speed).

## Known limits
- The shared free model quota is finite. With no daily caps, a very large burst can exhaust every provider's per-minute and
  per-day limits; visitors then see a short "try again" message instead of wrong output. More keys = more capacity.
- Streamlit Community Cloud (about 1 GB RAM) can run out of memory with hundreds of simultaneous sessions. For that scale host the
  Dockerfile on a bigger machine (for example a Hugging Face Space or a small VPS).
- Streamlit Community Cloud sleeps idle apps and restarts them; use `DATABASE_URL` for durable progress.
- Free AI providers can change terms or limits at any time.
- `APP_PASSWORD` (optional) puts the whole site behind an access code.
