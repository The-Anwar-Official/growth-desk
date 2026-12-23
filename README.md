# Knowledge-led Growth Desk

Growth desk for a small IT consulting business: leads and follow-ups, scores
with clear reasons, outreach drafts, an educational content planner, activity
reports, and a website assistant that answers only from approved answers.

Built by Anwar Ali ([GitHub](https://github.com/The-Anwar-Official) ·
[LinkedIn](https://www.linkedin.com/in/anwar-ali-dev/)).

## What is built

**Step 2 — Lead workspace**
- Register / log in / log out, business profile, tenant isolation on every query
- Leads: business/person name, contact person, phone, email, source
  (cold outreach, Instagram, YouTube, X, Facebook, website form, referral, other),
  services needed (Web Development, UI/UX, SEO, GEO/AEO, Google Business Profile,
  Social Media), notes, status (New → Contacted → Replied → Qualified →
  Call Booked → Customer / Lost), last interaction, next step, follow-up date
- Search, filter by status/source/service, overdue list, sort, pagination
- Duplicate warning by phone/email, archive instead of delete
- Activity log per lead, dashboard counts from real data

**Step 3 — Scoring and outreach drafts**
- Transparent rule-based score 0–100 (Hot / Warm / Cold) from service fit,
  source quality, engagement stage, contact completeness, follow-up recency.
  Every point shows its reason. This is **not AI** and makes no prediction claim.
- First-contact and follow-up draft generator (English / Roman Hindi,
  friendly / formal), editable, copy button, draft history per lead.
  **Draft only** — nothing is sent automatically; every draft has an opt-out line.

**Step 4 — Educational content planner**
- Content items: platform (Instagram / YouTube / X / Facebook), topic, format
  (Reel/Short, Story, Image, Carousel, Text post, Long video), caption/script
  draft, creative notes, CTA, audience segment, purpose, scheduled date/time
- Status flow Idea → Draft → In Review → Approved → Scheduled → Published
  (or Rejected), enforced on the server; approval queue with approve/reject
- Week calendar grouped by date, filters by platform/status/date, search
- Template draft helper (caption/script + educational angles) — clearly
  labelled template, **not AI**; edit before review
- **Manual publish only**: mark published and paste the post URL.
  No auto-publishing and no platform API claims

**Step 5 — Activity overview and website assistant**
- Reports from real data: leads by source/status/service, reply rate
  (replied-or-further ÷ contacted), qualified, calls booked, customers,
  follow-ups due/overdue, content by platform/status, published count,
  last 7/30 day activity, simple bar visuals
- Knowledge base of approved answers per business; the assistant answers
  **only** from those entries via keyword matching and hands off to a human
  when nothing matches — it never invents an answer
- Test chat in the app; visitor name/phone/service can be captured as a
  new lead (source: website form)
- Embedding the assistant on a public website is a future phase

**Optional Gemini AI — free tier only, hamesha free**
- Outreach drafts and assistant answers can use Google Gemini when a key is
  configured. Assistant answers stay grounded in the approved knowledge
  base only; if the answer is not there, it hands off to a human.
- **Ek bhi paisa nahi lagna chahiye:** do NOT enable billing on the Google
  account. The app caps AI at 50 requests/day/business by default (Settings
  can only lower it), makes exactly one attempt per request (no retry
  loop), and on quota/error automatically falls back to templates and
  approved answers. When the free quota ends, the app keeps working
  without AI. There are no paid features.
- AI can be switched off anytime in Settings.

All five steps are now built, plus the extra features below.

**Extra features**
- **WhatsApp click-to-chat**: lead page button opens `wa.me` (Indian numbers
  get +91 automatically) with the latest draft prefilled. Manual send only —
  you review and press send; nothing is auto-sent
- **CSV lead import**: upload a CSV (flexible headers: name/business, contact,
  phone/mobile, email, source, services `;`-separated, notes), preview first,
  duplicates and invalid rows are skipped and reported; sample CSV download
- **Quotations**: per lead, line items (description/qty/rate), discount,
  optional tax %, validity date, notes; totals calculated on the server with
  Decimal money; status Draft → Sent → Accepted/Rejected; clean printable
  view with business name — use the browser's Print → Save as PDF
  (no server PDF library); dashboard shows accepted quotation value
- **Today reminders**: overdue + due-today follow-ups and booked calls in one
  view, mark done or snooze 1 day, reminder banner on the dashboard.
  **In-app only** — no SMS/WhatsApp/push notification is sent
- **Website lead form**: public form per business at `/f/{slug}` (name,
  phone, email, service, message) with honeypot spam trap and rate limit;
  enquiries become leads (source: website form); iframe embed code in Settings
- **Team login**: Owner/Admin add members (email + temporary password, role
  Admin/Member), deactivate or change role; members share the same business
  data but cannot manage team, AI settings or exports; owner is locked
- **Hindi UI toggle**: English / हिन्दी (Devanagari) for main labels, nav and
  buttons; choice saved in the browser; English is the default
- **Export / backup**: leads CSV, content CSV and full JSON backup download
  (Owner/Admin only). Backups never contain passwords or API keys

## Stack

Python, FastAPI, Pydantic, SQLAlchemy, SQLite by default (PostgreSQL via
`DATABASE_URL`), pytest. Frontend is a mobile-first single page served by
FastAPI, dark premium design (Impeccable craft rules + Hallmark Console theme),
no CDN. Auth: PBKDF2 password hashing, httpOnly session cookie with hashed
token stored server-side, CSRF protection, login rate limit, security headers.

## Run locally

```bash
cd growth-desk
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
python scripts/seed_demo.py     # optional, fictional demo data
uvicorn app.main:app --reload   # http://localhost:8000
python -m pytest tests -q
```

Windows PowerShell: `py -m venv .venv; .venv\Scripts\Activate.ps1` then the
same pip / uvicorn commands.

Demo login after seeding: `demo@growthdesk.local` / `demo12345`
(demo data is fictional and labelled as such; never auto-loaded).

## Deploy on Vercel (free)

The repo is Vercel-ready: `api/index.py` exposes the FastAPI app to
Vercel's Python runtime and `vercel.json` routes every path to it
(the frontend in `web/` is bundled with the function).

1. Push this repo to GitHub, then in Vercel: **Add New → Project →
   Import** the GitHub repository. Framework preset: **Other**.
   No build command or output directory is needed.
2. Before deploying, add these **Environment Variables** in Vercel
   (Project → Settings → Environment Variables). Never put real
   values in code or GitHub:
   - `DATABASE_URL` — **required for real use.** A free Postgres
     connection string, e.g. from [Neon](https://neon.tech) or
     [Supabase](https://supabase.com) (use the pooled connection
     string if the provider offers one).
   - `GEMINI_API_KEY` — optional, free tier only. Do NOT enable
     billing on the Google account; without a key the app uses
     templates and approved answers.
   - `COOKIE_SECURE=1` — because Vercel serves over HTTPS.
3. Click **Deploy**. Open the deployment URL, register the business
   account, and log in. Check `https://<your-app>.vercel.app/api/health`
   returns `{"ok": true, ...}`.

> ⚠️ **Warning — data resets without `DATABASE_URL`:** if `DATABASE_URL`
> is not set, the app falls back to a temporary SQLite file in `/tmp`
> on Vercel. That storage is **ephemeral**: accounts, leads and all
> data **reset on cold starts and every redeploy**. It is only good
> for a first look. For production, always set `DATABASE_URL` to a
> free Postgres (Neon/Supabase) as above.

## Docker

```bash
docker compose up --build   # app on :8000 with PostgreSQL
```

Change the database password in `docker-compose.yml` before any real use,
set `COOKIE_SECURE=1` behind HTTPS, and put the app behind a reverse proxy.

## Configuration

See `.env.example`: `DATABASE_URL`, `COOKIE_SECURE`, and optional
`GEMINI_API_KEY` / `GEMINI_MODEL` / `GEMINI_DAILY_LIMIT`.

To enable AI on hosting: set `GEMINI_API_KEY` in your hosting provider's
secret/environment settings (Render/Railway/Vercel dashboard, never in
code). **The real key must never go to GitHub** — `.env` is gitignored and
only the empty placeholder in `.env.example` is committed. If a key ever
leaks, revoke it in Google AI Studio and create a new one. Do not enable
billing on the Google account; free tier only.

## Limitations (honest)

- No password-reset email yet; owner sets temporary passwords for team members
- Quotation PDF is browser print-to-PDF, not a generated PDF file
- Reminders are in-app only; no external notifications
- Public form rate limiting is in-memory (single instance)
- Scoring is rule-based guidance, not a prediction of who will buy
- Drafts are templates; a human must review and send every message
- No auto-publishing, no cold-message sending, no payment collection
- Content draft helper is template based; the website assistant uses
  Gemini only when configured (grounded in approved answers), otherwise
  keyword matching. Assistant embedding on an external website is a
  future phase
- In-memory login rate limiting suits a single instance
- No independent security audit has been done

## License

MIT © Anwar Ali
