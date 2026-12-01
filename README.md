# BOT CLOUD V2 — API Edition

A Python/Flask dashboard for managing separate Python deployments through the Bot-Hosting.net REST API. No Docker SDK, local container engine, or shell execution of uploaded customer code is required on the website host. Includes user accounts, admin controls, free/paid plans, wallet and ledger, manual bKash/Nagad/Rocket deposits, SSLCommerz integration, support tickets, project source editor, environment variables, provider power actions and cached CPU/RAM/log readings.

## Important: provider permission and limits

Bot-Hosting.net's terms (updated 2026-12-01) prohibit reselling hosting or raw compute to third parties without a written agreement. The default configuration is **private test mode**: only your administrator can create a free project; public registration, paid projects and deposits are disabled. Do not enable `PUBLIC_HOSTING_ENABLED=true` without written permission and compliance with payment, privacy and acceptable-use requirements. A website deployment itself consumes part of your account resource pool. Each bot consumes a separate slot, RAM, CPU and storage; the API does not give unlimited capacity. The provider's free plan requires manual renewal and may have only one deployment slot, so it may not fit both this website and a bot. BOT CLOUD plan prices are examples, not provider prices. No uptime guarantee is made.

Official references (checked 2026-12-02):
- https://bot-hosting.net/api
- https://bot-hosting.net/docs/developer/rest-api
- https://bot-hosting.net/docs/developer/api-keys
- https://bot-hosting.net/docs/guides/link-a-domain
- https://bot-hosting.net/legal

## Run on Bot-Hosting.net

1. Create a Python website/API deployment (Python 3.11+ recommended) with sufficient resources. Start with at least 512 MB for this dashboard; actual usage varies. Use a paid account with spare deployment slots for testing child bots.
2. Extract this ZIP. Upload the **contents** of `bot-cloud-v2/` to the deployment root, so `main.py` and `requirements.txt` are at the root. Do not upload a second nested folder accidentally.
3. In Settings → Developer, generate a private API key with these scopes: `deployments:read`, `deployments:write`, `deployments:power`, `files:write`, `env:read`, `env:write`. No shell, account, billing or SFTP scopes are needed. Use an account/project dedicated to this app, not an account containing unrelated critical services. Keep the key on the website deployment only; do not give it to users or child deployments.
4. Configure environment variables on the WEBSITE deployment. See `.env.example`. Required: `SECRET_KEY` (at least 32 random characters; generate locally with `python -c "import secrets; print(secrets.token_hex(32))"`), `ADMIN_EMAIL`, `ADMIN_PASSWORD` (12+ characters), `BH_API_KEY`, `PUBLIC_URL` (actual public HTTPS origin), `COOKIE_SECURE=true`. `PUBLIC_HOSTING_ENABLED=false` for private testing. The admin is seeded only on first startup; changing the environment password does not reset an existing account. Keep `STATE_DIR` on persistent deployment storage. Do not put database or secrets under `static/`.
5. Startup command: `python -m pip install -r requirements.txt && python main.py`. Entry file: `main.py`. The web server binds `0.0.0.0` to the provider's `SERVER_PORT`; if running elsewhere it uses `PORT` or 8080. Link a public HTTPS domain/subdomain in the panel. One process only: `main.py` starts both the Waitress web server and a single API controller thread. Do not run multiple replicas, a separate worker or `flask run` for normal hosting.
6. Open the HTTPS URL, log in as admin, deploy a free test bot using `examples/main.py`. Click Start. The controller creates a separate Python deployment and sends its code there. Wait for provisioning and provider startup. Use Stop/Restart/Delete and inspect the provider panel to verify. The app itself must remain online to enforce expiry and process actions.

## Local setup

Python 3.11+; create a venv, install dependencies, copy `.env.example` to `.env`, set values, use `COOKIE_SECURE=false` only for local HTTP and `PUBLIC_URL=http://localhost:8080`. Run `python main.py`. The dashboard runs without an API key but cannot provision or monitor remote bots. Do not expose local HTTP to the internet. Do not use a real API key in tests.

## Hosting behavior

- Upload a single `.py` (saved as `main.py`) or a ZIP of UTF-8 text files (max 2 MiB extracted text, 100 files; no binary files or symlinks). Entry path must be a safe relative Python filename. `requirements.txt` is installed in the remote deployment on startup. Your code is never executed by the dashboard process.
- A project is recorded and, for paid plans, charged when created; remote provisioning happens on Start. If provisioning fails or the provider is out of capacity, the local project remains and the admin must resolve the issue or manually refund wallet credit. Delete does not automatically refund. Confirm sufficient provider resources before accepting payments.
- Start/restart syncs the local source and variables, then powers on the deployment. Stop first before edits. Local source is authoritative; edits made directly in the remote panel may be overwritten. Remote runtime-generated files are not backed up or synced back. The provider can enforce different resource limits; the status page displays actual returned metrics, not simulated values.
- The browser requests cached readings every 5 seconds; the controller cycles about every 15 seconds by default, plus network and operation time. It throttles requests and honors HTTP 429 Retry-After. Last reading time and errors are shown. A running status is the provider's state, not proof that a bot works correctly.
- Expired/banned projects are stopped rather than deleted (they continue to occupy upstream slots). Renew and click Start again. Admin plan edits affect new purchases, not existing allocated RAM/CPU. No automatic upstream plan purchase, provider free-tier renewal, crash restart, billing/refund reconciliation or backup automation is included.
- The local controller records a durable pending flag before creation. If the provider may have created a deployment but the response is lost, the app blocks duplicate creation and marks it Needs admin review. In the admin panel locate `bc-<local project id>` in the provider, verify it belongs to this app, then enter its deployment ID; the controller can resume or delete it. If you confirm it does not exist, clear the flag and retry Start. Do not guess IDs. Never connect unrelated deployments.
- API keys are account-level secrets. User isolation relies on provider deployment isolation, and local owner checks. The application is a starter, not an audited commercial multi-tenant hosting service. Before public use arrange provider approval, security review, encrypted backups, abuse controls, email verification, admin MFA, operational monitoring, rate limit and quota review, and a privacy policy. SQLite and stored bot environment values are not encrypted at rest; restrict file access and keep secure backups. Do not log or expose secrets. Use a separate website deployment.

## Payments

After provider written approval, configure `PUBLIC_HOSTING_ENABLED=true` and restart. Manual deposit accounts: `BKASH_NUMBER`, `NAGAD_NUMBER`, `ROCKET_NUMBER`. Use authorized merchant/business arrangements. Minimum deposit BDT 20. Admin verifies actual receipt independently before approving, not merely a transaction ID. Approval and ledger credit are transactional and repeated approvals are rejected.

Automatic deposits use SSLCommerz sandbox by default (`SSL_LIVE=false`); set `SSL_STORE_ID` and `SSL_STORE_PASSWORD`. `PUBLIC_URL` must be reachable over HTTPS for IPN callbacks. Merchant approval and sandbox verification are required before `SSL_LIVE=true`. The backend verifies the gateway validation ID, transaction ID, amount, BDT currency and risk level before crediting the wallet; repeat notifications are idempotent. Pending/failed gateway sessions need admin reconciliation. A browser redirect alone does not credit funds. Test with sandbox only first.

## Tests and limitations

`python -m unittest discover -s tests -v` runs local HTTP/database/payment mocks and provider request-shape tests, without real deployments or payment charges. The package was checked for Python syntax and JavaScript syntax; provider tests use mocked HTTP. Live integration requires your account and key. This public-beta API may change; check provider documentation and test the full workflow before opening access.

Verification in this build environment: all Python files compiled, all Jinja templates compiled, JavaScript syntax passed, and 3 mocked provider tests passed. Flask is not installed in this environment, so the HTTP/database/payment test suite could not run here. No live provider or payment calls were made.
