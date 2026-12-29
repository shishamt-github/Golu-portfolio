# Golu Kumar Portfolio

Portfolio website with a Python messaging API and a password-protected MongoDB inbox.

## Requirements

- Python 3.11 or newer
- A MongoDB connection URI

## Run locally

1. Create and activate a virtual environment, then install dependencies:

   ```bash
   python -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```

   On Windows PowerShell, activate with `.venv\Scripts\Activate.ps1`.

2. Copy `.env.example` to `.env` and set:

   - `MONGODB_URI` to your MongoDB connection URI. The database name can be included in the URI; otherwise the app uses `golu_portfolio`.
   - `ADMIN_PASSWORD` to a private admin password.
   - `SESSION_SECRET` to a random secret of at least 32 characters. Generate one with:

     ```bash
     python -c "import secrets; print(secrets.token_urlsafe(48))"
     ```

   - `APP_ENV=production` when hosting over HTTPS; leave it as `development` locally.

   Keep `.env` private; it is ignored by Git.

3. Start the web app:

   ```bash
   python -B -m uvicorn main:app --reload
   ```

   Open <http://127.0.0.1:8000>. For hosting, use `python -B -m uvicorn main:app --host 0.0.0.0 --port <your-port>`.

## One-time Neon data migration

The old app used Neon Object Storage (individual JSON files), not a Neon SQL database. `seed.py` reads those objects without changing or deleting them, saves a local `neon_messages_backup.json`, saves a copy in MongoDB's `legacy_neon_backups` collection, and imports the messages into the MongoDB `messages` collection.

Before removing the old Neon settings from your existing `.env`:

1. Create the MongoDB database/cluster and add `MONGODB_URI` to the existing `.env`. Keep its old `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_ENDPOINT_URL_S3`, `AWS_REGION`, and `NEON_STORAGE_BUCKET` values temporarily; they are used only by the migration script.
2. Install dependencies and run:

   ```bash
   python seed.py
   ```

3. Check the script's import counts and verify the inbox in `/admin`. Keep the local JSON backup somewhere safe. Only after verifying the backup and import, remove the five old Neon `AWS_*`/`NEON_STORAGE_BUCKET` settings from `.env`; the running app uses only `MONGODB_URI`, `ADMIN_PASSWORD`, `SESSION_SECRET`, and optional `APP_ENV`.

The migration keeps one portfolio-access record for repeated contact details while retaining every distinct message. The full unfiltered old data remains in both backups. Running the script again with the same old data is safe.

## Messaging and admin

- Contact-form submissions are validated by `POST /api/messages` and saved in MongoDB. A submission requires a name, a message (up to 500 characters), and at least one valid Instagram, Telegram, or WhatsApp contact.
- Instagram and Telegram contact IDs accept ordinary text (including symbols) up to 79 characters. WhatsApp asks only for a 10-digit Indian number; the fixed `+91` prefix is added automatically.
- Visit <http://127.0.0.1:8000/admin> and sign in with `ADMIN_PASSWORD` to view the latest 200 messages or delete a message.
- New submissions start with the `New` status. Admins can change a message to `Messaged`, `Solved`, or `Failed to solve`, and filter the inbox by status. Older messages without a stored status are treated as `New`.
- Visitors first see a blurred access screen. Submitting a name and at least one valid contact unlocks the portfolio and saves the visitor in the same inbox as `User#1`, `User#2`, and so on. If a contact is already registered, the app welcomes the visitor back by name and shows their existing visitor username instead of saving another copy.
- Admin sessions are signed, expire after 12 hours, and use CSRF tokens on form actions.
- The Python app serves the portfolio page and its CSS/JavaScript as well as the API. If you host the static site separately, configure the hosting platform to proxy `/api/messages` to this app on the same origin.

For production, use HTTPS, set `APP_ENV=production` so the admin session cookie is HTTPS-only, and keep `MONGODB_URI`, `ADMIN_PASSWORD`, and `SESSION_SECRET` in your hosting provider's secret manager. Do not commit or publicly upload `.env`.

## Tests

```bash
python -m unittest discover -s tests
```
