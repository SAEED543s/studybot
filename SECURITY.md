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
- Limits: generations per visitor per day, a global daily cap, questions per visitor per day, pages, sections, audio minutes, upload size (100 MB).
- At most `MAX_CONCURRENT_RUNS` (default 3) generations run at once; others wait in a queue and then get a "try again" message.
- A failed generation refunds the visitor's slot. The slot is reserved before work starts, so parallel tabs cannot bypass the limit.
- Visitor identity uses the right-most `X-Forwarded-For` entry (the one added by the host's proxy). A determined attacker with many IPs
  can still use the free quota; the global cap is the backstop.
- Zip-bomb and decoded-size guards, image decompression limits, ffmpeg time limit, PDF page cap.
- Providers that fail are put on exponential cooldown; keys that are rejected disable the whole provider. `tests/test_load.py`
  runs 150 simultaneous visitors against rate-limited, dropping and garbage-returning providers with zero failures.

## Known limits
- Streamlit Community Cloud sleeps idle apps and restarts them; use `DATABASE_URL` for durable progress.
- Free AI providers can change terms or limits at any time.
- `APP_PASSWORD` (optional) puts the whole site behind an access code.
