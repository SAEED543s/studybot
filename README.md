# StudyBot — upload any study file, get a verified summary, expected questions and MCQs

<img src="assets/presenting.jpg" alt="Saeed Ismail presenting" width="320">

Built by **Saeed Ismail**, Mechatronics Engineering.

Free for everyone: no sign-up, no API key. The server chains many free open-model providers and fails over
automatically, so the site keeps working when one hits its limit.

**Files:** PDF · Word (.docx) · PowerPoint (.pptx) · Excel/CSV · text/Markdown/HTML/JSON · images (OCR; plus
diagram understanding when a Gemini key is set) · ZIP of these · **audio/video lectures and mic recordings**
(free speech-to-text: Groq Whisper → Gemini → Hugging Face Whisper). Not supported: old .doc/.ppt/.xls (re-save as the
new format).

**Ask a question:** type something you do not understand; the site reads the relevant part of your file, searches Wikipedia, arXiv and OpenAlex (papers, with DOI), and answers with a step-by-step explanation, a diagram, a question-and-answer walkthrough, and numbered sources with real links. You can then ask for a short exam on it: each question is checked against a quote, you answer, and you get your score with your answer, the correct answer and the reason for every question (downloadable). It also searches the open web like a search engine (Arabic questions are searched in Arabic, results are biased to Egypt by default via `SEARCH_COUNTRY`) and, when you mostly want to be taken somewhere, lists the websites first. All links come from search results, never from the model. Add `TAVILY_API_KEY` or `BRAVE_API_KEY` for better web results; without one it uses DuckDuckGo on a best-effort basis.

**Durable progress:** set `DATABASE_URL` (a free Supabase Postgres works) so practice progress and usage limits survive redeploys. See `SECURITY.md` for the safety measures.

**Choices before generating:** language (English / simplified Arabic MSA / Egyptian + English terms), summary style
(plain text or diagrams + tables + charts), delivery (on screen, PDF, Word). The summary can be read aloud
(browser text-to-speech, no server cost). Voice and Arabic need the packages in `packages.txt` (Pango + Noto fonts).

## Run locally
```bash
pip install -r requirements.txt
export GROQ_API_KEY=...            # any free key(s) from .streamlit/secrets.toml.example
streamlit run app.py
pip install -r requirements-dev.txt
python tests/test_pipeline.py && python tests/test_readers.py && python tests/test_router.py   # offline, no keys
```
OCR needs the `tesseract` binary (`apt install tesseract-ocr`); `packages.txt` does this on Streamlit Cloud.

## Deploy (free)
### Streamlit Community Cloud
1. Push this folder to GitHub (`.gitignore` excludes secrets/cache/db).
2. share.streamlit.io → **New app** → your repo, main file `app.py`.
3. **Advanced settings → Secrets**: paste the keys you created (see `.streamlit/secrets.toml.example`).
4. Deploy. You get a public URL anyone can open. Storage is ephemeral: practice progress resets on restart.

### Docker (Render / Railway / Fly.io / Hugging Face Docker Space / VPS)
```bash
docker build -t studybot . && docker run -p 8501:8501 -v studybot-data:/data \
  -e GROQ_API_KEY=... -e GEMINI_API_KEY=... -e OPENROUTER_API_KEY=... studybot
```
Mount a volume on `/data` to keep SRS progress, fair-use counters and the result cache.

## How failover works (`studybot/router.py`)
- Each provider's `/models` list is queried at startup (and every 6 h); the best text models are picked
  (OpenRouter: only models priced 0). No hard-coded model IDs to go stale. Pin with `<PROVIDER>_MODELS=a,b`.
- A model that returns 429/quota/5xx/timeouts is put on cooldown (exponential backoff); the next model answers.
  Bad keys disable the whole provider; bad JSON / truncated answers move to the next model.
- Paid providers are used only if `ALLOW_PAID_FALLBACK=1` and you add a key. Consumer chat subscriptions
  (consumer chat apps such as ChatGPT) cannot be used as an API.
- If every model is busy the visitor sees "try again in a few minutes" instead of low-quality output.

## How accuracy is enforced (same for every model)
1. Every question must carry a **verbatim quote** from the file → checked in code (word-bigram match ≥ 0.8).
2. MCQ and true/false are re-solved **blind by a different model** (when available); disagreement, a second defensible
   answer, or "not answerable" → rejected (listed under "Rejected"). Open questions get the quote check only.
3. Answers missing required fields (truncated) are retried on another model; unverifiable sections show nothing.
4. Near-duplicates removed; answer positions shuffled in code.

## Limits you should know
- The free quota is shared by all visitors. There are no daily caps by default; extra keys add capacity, and the router moves from model to model automatically. Cached packs are free.
- Free providers may log or train on prompts: the site tells visitors not to upload confidential files.
- Open models are weaker than top commercial ones: expect more rejected questions. Always read the quote under a question.
- Arabic output is verified for PDF/Word layout; Arabic *input* documents, handwriting and noisy recordings are less tested. AI-drawn diagrams can contain mistakes (they are labelled). Free-tier limits and model names change over time.
