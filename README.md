# Cybersecurity Radio

https://cybersecurityradio.ber.kim

Security podcasts, transcribed and read for the problems the people on them keep raising.
Each problem is kept with a word-for-word quote, the speaker and a timestamp; recurring
problems are grouped into themes that are rebuilt every week.

## How it runs

A GitHub Actions job (`.github/workflows/update.yml`) runs every day at 10:23 UTC:

1. Restores the station databases from a private storage bucket (Cloudflare R2 or any
   S3-compatible store). Transcripts live only there, never in this repo.
2. For each station, reads the RSS feed and picks episodes newer than the station's `since`
   date (in `pipeline/core.py`) that have not been processed. At most 2 per station per run.
3. Downloads the audio, transcribes it with OpenAI's Whisper API, separates voices
   (ECAPA + clustering), names the speakers, cuts the episode at topic changes, and asks
   Claude to list the problems raised in each piece.
4. Drops any quote that is not word for word in the transcript.
5. Re-clusters each station's problems into themes.
6. Builds the static site into `_site/`, deploys it to GitHub Pages, and uploads the updated
   databases back to the bucket, plus a dated snapshot under `backups/`.

A push to `main` rebuilds the site only, without checking feeds.

If a station fails, the others still run and the site still deploys; the job shows red.

## Layout

| Path | What |
|---|---|
| `run.py` | Orchestrator: all stations, then the site |
| `pipeline/` | Stages: `ingest`, `fetch`, `transcribe`, `turns`, `diarize`, `speakers`, `segment`, `extract`, `verify`, `cluster`, `digest`, `site` |
| `pipeline/llm.py` | The one place Claude is called (structured JSON, refusal fallback) |
| `pipeline/prompts/extract_system.md` | The extraction prompt |
| `site/home.html` | Home page template and editorial copy |
| `site/covers/` | Show cover art (belongs to each show) |
| `sql/schema.sql` | Database schema |

## Secrets (repo Settings → Secrets and variables → Actions)

- `ANTHROPIC_API_KEY`: problem extraction, speaker naming, theme names (`claude-opus-5-5`).
- `OPENAI_API_KEY`: transcription (Whisper API, about $0.36 per audio hour).
- Optional: set the variable `CSR_ASR=groq` and the secret `GROQ_API_KEY` to transcribe with Groq instead.
- `STORAGE_KEY_ID`, `STORAGE_SECRET`: bucket access key (read + write, this bucket only).
- `STORAGE_ENDPOINT`: e.g. `https://<account-id>.r2.cloudflarestorage.com` for R2.
- `STORAGE_BUCKET`: bucket name.
- Optional variable `STORAGE_REGION` (defaults to `auto`, which is what R2 wants).

## Run it locally

```bash
python3.12 -m venv .venv && . .venv/bin/activate
pip install torch torchaudio && pip install -r requirements.txt
aws s3 sync s3://<bucket>/data data --endpoint-url <endpoint>   # needs the bucket key
python run.py --dry        # what's new, no downloads, no API calls
python run.py --site-only  # rebuild _site/ from the databases
python run.py              # the full thing (needs the Anthropic and OpenAI keys)
```

## Adding a station

Add it to `SHOWS` in `pipeline/core.py` (feed, hosts, `since`), to `STATIONS` in
`pipeline/site.py` (card copy, cover, listen link), and drop a square cover in `site/covers/`.
