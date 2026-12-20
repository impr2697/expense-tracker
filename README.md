# Monthly Ledger

Flask backend, HTML/CSS/JS frontend (`public/`), one JSON document for storage.
Locally it uses `data.json`. On Vercel it stores the same JSON in Upstash Redis.

## Run locally
    pip install -r requirements.txt
    python app.py
Open http://localhost:5000

## Deploy to Vercel
1. Push this folder to a GitHub repository.
2. On vercel.com/new, import the repository (Flask is detected automatically). Do not deploy yet.
3. Add an Upstash Redis database (Storage tab or Marketplace) and connect it to the project.
4. Settings > Environment Variables: add SECRET_KEY (a long random value).
   Generate one: python -c "import secrets; print(secrets.token_hex(32))"
5. Deploy. Open the URL, create your account, add an expense, refresh to confirm it saved.
6. Optional: add REGISTRATION_OPEN=false and redeploy so nobody else can sign up.

## Notes
- The whole ledger is one JSON value; simultaneous writes from many users could overwrite each other.
  Fine for one person or a household.
- Never commit data.json or .secret_key (already in .gitignore).
