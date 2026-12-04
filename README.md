# AI Critical Thinking Lab

Flask web app for the AI Critical Thinking Lab project.

Implementation and verification of the three improvement phases: [docs/implementation-phases.md](docs/implementation-phases.md).

## Quick Start

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
python run.py
```

Open `http://127.0.0.1:5000`.

## Deploy on Render

This repo includes `render.yaml` for Render Blueprint deploys.

Render settings:

```text
Build Command: pip install -r requirements.txt
Start Command: gunicorn run:app --bind 0.0.0.0:$PORT --workers 1 --threads 4 --timeout 120
```

Set these environment variables in Render:

```env
SECRET_KEY=<generate a strong secret>
DATA_DIR=/tmp/critical-thinking-data
ADMIN_USERNAME=<admin username>
ADMIN_PASSWORD=<admin password>
GEMINI_API_KEYS=key1,key2,key3
GEMINI_MODEL=gemini-3.5-flash
GEMINI_THINKING_LEVEL=minimal
GEMINI_TIMEOUT_SECONDS=45
GEMINI_KEY_COOLDOWN_SECONDS=60
```

The free Blueprint restores the bundled classroom data on each fresh instance.
Free Render services do not support persistent disks: new activity after deployment
is temporary and can be lost when an instance restarts. For permanent storage,
attach a persistent disk on a supported paid plan and set `DATA_DIR` to its mount
path, or move runtime storage to a database. The seed importer also works on an
existing disk and preserves existing credentials, grades and student work.

The deployment bundle includes accounts and the imported learning data, with
password hashes instead of plaintext credentials. It does not contain `.env`,
API keys, private source spreadsheets, PDF books, logs or local backups.
See [docs/render-data.md](docs/render-data.md) for details.

## Gemini Config

Put all valid keys in `.env` as a comma-separated list:

```env
GEMINI_API_KEYS=key1,key2,key3
GEMINI_MODEL=gemini-3.5-flash
```

The backend rotates keys per request, cools down a key after HTTP 429, disables invalid/auth-failed keys, and avoids logging raw key values.

Gemini 3 Flash uses `GEMINI_THINKING_LEVEL=minimal` by default to reduce latency
for short tutoring responses. Set it to `high` if more internal reasoning is
needed, or an empty value to use the provider default. This setting is sent only
for Gemini 3 Flash models; other model families retain their own defaults.

AI requests share a 35-second retry budget by default. Socratic chat allows 60 seconds
across two keys (up to 30 seconds each), while its browser request waits 75 seconds.
`GEMINI_TIMEOUT_SECONDS`
limits each network read rather than multiplying the total wait by the number of
keys. Socratic chat restores
the question on failure, and allows retry. Assignment chat returns an explicitly
labelled self-study hint if Gemini is unavailable. Check Render logs for
`Socratic Gemini unavailable` or `Assignment chat Gemini unavailable` to diagnose
provider errors; a healthy `/health` endpoint alone does not verify AI responses.

## Gemini Test Page

Open:

```text
http://127.0.0.1:5000/app/gemini
```

Useful endpoints:

```text
GET  /api/gemini/status
POST /api/gemini/test
```

`POST /api/gemini/test` expects:

```json
{
  "prompt": "Write 3 Socratic questions."
}
```
