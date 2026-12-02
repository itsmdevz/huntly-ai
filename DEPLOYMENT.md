# Host Huntly AI as a web app

This setup makes Huntly accessible through an HTTPS URL in a browser. Users do not install Python or download the app. The included Render Blueprint is a starting point; you must create the service in your own hosting account and configure the secrets.

## Important account model

The current Huntly CRM uses one configured Google account / Google Sheet. The password login added here protects that **single shared workspace**. Anyone you give the shared password to can see and change the same leads. This is not a multi-tenant customer SaaS with separate user accounts or per-user data isolation.

## 1. Prepare Google access

1. On your own computer, follow the existing README's Google setup.
2. Install Huntly locally and run `huntly auth` to create `.huntly/token.json`.
3. Make sure the Google OAuth consent screen is configured appropriately. A Google app left in Testing can have refresh-token limitations.
4. Keep `credentials.json` and `.huntly/token.json` private. Never commit or send them to users.

Encode the two JSON files for hosting environment secrets.

**PowerShell**
```powershell
[Convert]::ToBase64String([IO.File]::ReadAllBytes("credentials.json"))
[Convert]::ToBase64String([IO.File]::ReadAllBytes(".huntly/token.json"))
```

Copy each output directly into the matching hosting secret. These values grant access to your Google account; treat them like passwords.

## 2. Deploy to Render

1. Put this project in a **private** GitHub repository. Confirm `.env`, `credentials.json`, `.huntly/`, and token files are not committed.
2. In Render, create a new **Blueprint** from that repository and use `render.yaml`.
3. Set these environment variables in the Render service:
   - `HUNTLY_DASHBOARD_PASSWORD`: a long, unique password (at least 16 characters recommended).
   - `HUNTLY_GOOGLE_CREDENTIALS_B64`: base64 output from `credentials.json`.
   - `HUNTLY_GOOGLE_TOKEN_B64`: base64 output from `.huntly/token.json`.
   - Add your normal Huntly configuration variables too, such as `HUNTLY_SENDER_NAME`, portfolio/reel URLs, AI provider keys, and `YOUTUBE_API_KEY`, as needed.
4. Deploy and wait for the service health check to pass.
5. Open the HTTPS service URL. Share the URL and shared workspace password only with trusted users.

The server reads Render's `PORT`, serves the web UI, and uses an HttpOnly, SameSite session cookie after login. HTTPS is provided by the hosting platform. Sessions expire after 12 hours and are invalidated when the server restarts.

## Data and production limitations

- The CRM records remain in the configured Google Sheet. Configure and test Google access before relying on the hosted service.
- The in-memory login sessions and run status are reset on restart. Long-running jobs can be interrupted by restarts or sleeping free-tier instances.
- The single shared password is not suitable for selling access to unrelated customers. For that, build real accounts (email verification, password reset, per-user/tenant database isolation, roles, audit logs and billing) and migrate from the current single-user Google OAuth model.
- Do not enable automatic sending until you have verified your configuration and tested in dry-run mode. The existing default draft-first workflow is safer.
- A deployment URL is not created by editing this repository. You must connect a hosting account, configure secrets, and deploy it yourself.
