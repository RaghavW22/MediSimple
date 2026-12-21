# MediSimple
AI-powered platform that simplifies medical reports into easy insights. Users paste or upload reports, and the system analyzes key parameters like sugar and BP, detects risks, calculates a health score, and provides simple explanations with diet and lifestyle suggestions for better understanding.

## Running MediSimple

Use Python 3.11 from the repository root. Install with `python -m pip install -r requirements.txt`, run `python -m unittest -v`, then start `python backend/app.py`. Open http://127.0.0.1:5000. Flask serves the files under `frontend/` and the API together. The older top-level HTML files and Main_App are outside the deployed app.

## Render

Use the existing MediSimple Python web service connected to main, with the repository root as the working directory. The build command is `pip install -r requirements.txt`. Use the start command in Procfile without the web prefix. Check GET /health for process health. The Blueprint describes new setups. Changes to it do not automatically reconfigure a manually managed service.

For a new Supabase project run supabase_schema.sql once. Set SUPABASE_URL and SUPABASE_KEY on the server, using the backend service role key. Set a separate random SECRET_KEY for sessions. Existing deployments without it derive a signing secret from SUPABASE_KEY. Rotating either active signing secret invalidates sessions and report links. SQLite is for local use only.

Configure GROQ_API_KEY and GROQ_MODEL for chat. For scans use MEDGEMMA_ENDPOINT_URL with MEDGEMMA_MODEL and optional HF_TOKEN, or GEMINI_API_KEY and GEMINI_MODEL for fallback. Keep credentials out of Git and the browser. Review third-party processing and retention before using patient data.

Sign in again after upgrading. Legacy passwords are hashed on successful sign-in. Report QR codes grant access for five minutes, even after logout. Use synthetic data for deployment checks.
