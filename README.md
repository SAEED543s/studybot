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

## Architecture

How the pieces fit together:

```mermaid
flowchart TB
    V[Visitor browser] -->|upload files, voice, questions| UI[Streamlit app<br/>app.py + theme.py]
    UI --> RD[Readers<br/>PDF, Word, PPT, Excel, images, zip]
    UI --> AU[Audio and video<br/>ffmpeg chunks + speech-to-text chain]
    RD --> PL[Pipeline<br/>pipeline.py]
    AU --> PL
    PL <-->|every model call| RT[LLM router<br/>router.py]
    RT <--> P1[Free providers<br/>Groq, Cerebras, Gemini, OpenRouter,<br/>Mistral, NVIDIA, HF, more]
    PL --> VF[Verifier<br/>quote check + blind re-solve]
    VF --> OUT[Results<br/>summary, questions, MCQs, concept map]
    OUT --> EX[Export<br/>PDF, Word, HTML, Markdown]
    UI --> RS[Ask and exam<br/>research.py]
    RS -->|real links only| WEB[Web search<br/>Tavily, Brave or DuckDuckGo,<br/>Wikipedia, arXiv, OpenAlex]
    RS <--> RT
    UI <--> DB[(Progress and usage<br/>SQLite or Postgres)]
```

### From upload to verified results

```mermaid
flowchart TD
    A[Files uploaded] --> B[Read and split into sections]
    B --> C{Audio or video?}
    C -->|yes| D[Cut into 10 min pieces and transcribe]
    C -->|no| E[Sections]
    D --> E
    E --> F[Per-section job, up to 8 in parallel]
    subgraph job [For each section]
        F --> G[Analyze: key points, definitions, visuals]
        G --> H[Generate questions with a verbatim quote]
        H --> I{Quote found in the file?}
        I -->|no| X[Rejected]
        I -->|yes| J[Different model solves it blind]
        J --> K{Same answer, only one defensible?}
        K -->|no| X
        K -->|yes| L[Accepted]
    end
    L --> M[Merge, remove duplicates, shuffle answers]
    M --> N[Results page and exports]
```

### Model failover loop (never stops)

```mermaid
flowchart TD
    S[Model call] --> M1[Pick the least busy healthy model]
    M1 --> R{Result}
    R -->|good JSON| OK[Return answer]
    R -->|429, quota, 5xx, timeout| CD[Cooldown with exponential backoff]
    R -->|bad key| DP[Disable that provider]
    R -->|bad or truncated JSON| NX[Try another model]
    CD --> M1
    DP --> M1
    NX --> M1
    M1 -->|everything is busy| BUSY[Ask the visitor to try again shortly]
```

### Ask a question, then an exam

```mermaid
sequenceDiagram
    actor U as Student
    participant A as App
    participant L as LLM router
    participant W as Web and paper search
    U->>A: Question
    A->>L: Plan: queries, language, learn or find
    A->>W: Search (country and language aware)
    W-->>A: Real titles, snippets, URLs
    A->>A: Pick matching excerpts from the uploaded file
    A->>L: Write explanation using only excerpts and numbered sources
    L-->>A: Explanation, diagram, Q and A, follow-ups
    A-->>U: Answer with citations and source links
    U->>A: Give me an exam
    A->>L: Make questions, verify with quotes and a second model
    A-->>U: Exam, then score, correct answers and reasons
```

### Code map
| Path | Role |
|---|---|
| `app.py` | Streamlit UI, stages, exports, Ask panel, usage gate |
| `studybot/theme.py` | Animated stage backgrounds, sidebar identity card, styling |
| `studybot/readers.py`, `pdf_reader.py` | File parsing, OCR, section splitting |
| `studybot/audio.py` | Audio and video chunking and transcription |
| `studybot/pipeline.py` | Per-section analyze, generate, verify jobs |
| `studybot/router.py` | Provider discovery, cooldowns, failover, load spreading |
| `studybot/research.py` | Web, Wikipedia and paper search, tutor answer, exam and grading |
| `studybot/report.py` | PDF (WeasyPrint) and Word (python-docx, right-to-left aware) |
| `studybot/srs.py` | Practice progress and usage counters (SQLite or Postgres) |
| `tests/` | Offline unit, load and browser tests (fake providers, no keys) |

## Owner dashboard
Open `<your app url>/?admin=1` and enter the `ADMIN_PASSWORD` you set in Secrets. It shows unique visitors, visits, who is online now,
the growth curve, packs made and failed, questions asked, exams taken, file downloads (PDF, Word, ...), busy hours, devices, failure causes
and site health (models ready per provider). Only anonymous events are stored (a hash of the network address, a random session id, an event
name), never file contents. Set `DATABASE_URL` so the numbers survive restarts. Five wrong passwords lock the page for 15 minutes.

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
- A paid OpenAI-compatible model is used only if `ALLOW_PAID_FALLBACK=1` and you add its key. Consumer chat subscriptions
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
