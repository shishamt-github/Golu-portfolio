# Golu Kumar Portfolio

Portfolio website with a Python messaging API and a password-protected admin inbox backed by Neon Object Storage.

## Requirements

- Python 3.11 or newer
- A Neon Object Storage bucket

## Run locally

1. Create and activate a virtual environment, then install dependencies:

   ```bash
   python -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```

   On Windows PowerShell, activate with `.venv\Scripts\Activate.ps1`.

2. Copy `.env.example` to `.env`. Fill in the Neon Object Storage values from your Neon credentials:

   - `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_ENDPOINT_URL_S3`, and `AWS_REGION` are the standard Neon Object Storage credential variables.
   - Set `NEON_STORAGE_BUCKET` to the name of a bucket that already exists in the same Neon project and branch. Use a lowercase S3-compatible name (3-63 letters, numbers, or hyphens); the credential must have storage read and write permissions.

   Then choose a private `ADMIN_PASSWORD` and generate a session secret:

   ```bash
   python -c "import secrets; print(secrets.token_urlsafe(48))"
   ```

   Put the generated value in `SESSION_SECRET`. Keep `.env` private; it is ignored by Git.

3. Start the web app:

   ```bash
   python -B -m uvicorn main:app --reload
   ```

   Open <http://127.0.0.1:8000>. Messages are saved as individual JSON objects under the `messages/` prefix in your Neon bucket.

   `-B` prevents Python from writing `.pyc` files into `__pycache__`; the app does not depend on those files. For hosting, use `python -B -m uvicorn main:app --host 0.0.0.0 --port <your-port>` (or set `PYTHONDONTWRITEBYTECODE=1` in the hosting environment).

## Messaging and admin

- Contact-form submissions are validated by `POST /api/messages` and saved to Neon Object Storage. The API requires a name, a message (up to 500 characters), and at least one valid Instagram, Telegram, or WhatsApp contact.
- Instagram and Telegram contact IDs accept ordinary text (including symbols) up to 79 characters. WhatsApp asks only for a 10-digit Indian number; the fixed `+91` prefix is added automatically.
- Visit <http://127.0.0.1:8000/admin> and sign in with `ADMIN_PASSWORD` to view the latest 200 messages or delete a message.
- New submissions start with the `New` status. Admins can change a message to `Messaged`, `Solved`, or `Failed to solve`, and filter the inbox by status. Older messages without a stored status are treated as `New`.
- Visitors first see a blurred access screen. Submitting a name and at least one valid contact unlocks the portfolio for that browser session and saves the visitor in the same inbox as `User#1`, `User#2`, and so on.
- Admin sessions are signed, expire after 12 hours, and use CSRF tokens on form actions.
- The Python app serves the portfolio page and its CSS/JavaScript as well as the API. If you host the static site separately, configure the hosting platform to proxy `/api/messages` to this app on the same origin.
- This implementation uses Neon Object Storage directly, so it does not require `DATABASE_URL` or a Postgres database. Keep the storage access key and secret private; do not commit your `.env` file.
- If sending returns `503`, check the Python app's server logs for the Neon Object Storage error code and request ID. `AccessDenied` usually means the access key/secret are incorrect or missing storage write permission; `NoSuchBucket` means `NEON_STORAGE_BUCKET` is wrong or the bucket is not in the same project/branch as the endpoint. Confirm `AWS_REGION` matches the region in `AWS_ENDPOINT_URL_S3`. Temporary storage errors are retried automatically.

For production, use HTTPS, set `APP_ENV=production` so the admin session cookie is HTTPS-only, and keep the storage credentials, `ADMIN_PASSWORD`, and `SESSION_SECRET` in your hosting provider's secret manager. Do not commit or publicly upload `.env`.

## Tests

```bash
python -m unittest discover -s tests
```