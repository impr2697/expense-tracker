# Monthly Ledger

Flask backend, HTML/CSS/JS frontend (`public/`). Data is one JSON document.
With `DATABASE_URL` set it is stored in Postgres (a JSONB row); without it, in `data.json` locally.

## Run locally
    pip install -r requirements.txt
    python app.py
Open http://localhost:5000 (uses data.json). To test with Postgres, set DATABASE_URL first.

## Deploy to Vercel
1. Push this folder to GitHub and import it at vercel.com/new (Flask is detected automatically).
2. Settings > Environment Variables (enable for Production):
   - DATABASE_URL = your Postgres connection string
   - SECRET_KEY   = long random value: python -c "import secrets; print(secrets.token_hex(32))"
   - REGISTRATION_OPEN = false  (optional, after you have created your account)
3. Deploy (or Redeploy after changing variables).
4. Open /api/health. You want: "ok": true, "storage": "postgres".
5. Create your account and add an expense.

The app creates its own table (ledger) on first use. Writes lock the row, so simultaneous saves are safe.
Never commit data.json or .secret_key (already in .gitignore).
