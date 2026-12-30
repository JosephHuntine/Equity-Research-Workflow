# Host Equity Research Desk online

Use a Linux server with Docker Engine and Docker Compose. Point a DNS name such as `desk.example.com` at the server and allow inbound TCP ports 80 and 443. Caddy obtains and renews the HTTPS certificate. [Caddy HTTPS requirements](https://caddyserver.com/docs/automatic-https#public-domain-names)

## Set up the server

1. Copy the project source to the server and enter the directory containing `compose.yaml`. The deployment uses a fresh data volume. Copy only the saved runs you intend to give to each account.
2. Create `.env` from `.env.example` on the server. Add `DESK_DOMAIN=desk.example.com` using your actual lowercase hostname, and set `GOOGLE_API_KEY` and `SEC_USER_AGENT` for live ticker runs. The SEC value should include a name or organization and a contact email. The fictional demo can run with the provider credentials empty. Use single quotes in `.env` for values containing literal dollar signs. [Compose environment file syntax](https://docs.docker.com/compose/how-tos/environment-variables/variable-interpolation/#env-file-syntax)
3. Generate a hash for each invitee's password. The command prompts for the password. [Caddy password hashing](https://caddyserver.com/docs/command-line#caddy-hash-password)

   ```sh
   docker run --rm -it caddy:2-alpine caddy hash-password
   ```

4. Create `.env.hosted-users` beside `compose.yaml` with one entry per line. Replace the placeholders with the full hashes. Usernames must start with a lowercase letter or digit and can contain up to 64 lowercase letters, digits, underscores, or hyphens. Use a distinct username for each person and keep both `.env` files private.

   ```text
   alice <alice's full password hash>
   bob <bob's full password hash>
   ```

5. Start the service and verify provider access if you enabled live research.

   ```sh
   docker compose config --quiet
   docker compose up --build -d
   docker compose exec desk python desk.py --check-api
   ```

6. Visit `https://desk.example.com` using your domain. Sign in and share the URL and each person's own credentials privately. Users can run research, adjust assumptions, review results, and render reports from their accounts.

## Try it with fictional data

Generate a demo for an existing account such as `alice`.

```sh
docker compose exec desk python -m examples.demo --output /data/runs/alice
```

Sign in as `alice` and choose **Open latest report**. Try **Analyst review**, **Save review draft**, and **Approve and render** using the fictional analyst details. Sign in as `bob` in a separate browser profile to confirm that his workspace has its own saved runs.

## Operate the service

- The host supplies provider credentials for all live research and AI chat. Invite users under a provider account and usage budget you control. Each account can run one research job at a time. Only configure optional WRDS credentials if your account permits the intended hosted use. The standard image supports SEC, Gemini, and the existing network market-data sources. The optional LSEG Workspace desktop integration requires a separately configured environment.
- To add or revoke an account or rotate a password, edit `.env.hosted-users` and run `docker compose down` followed by `docker compose up -d`. Wait for active ticker runs to finish before restarting. Avoid reassigning usernames because the saved runs belong to the username.
- Back up the `research_runs` volume. Completed runs and review files survive restarts. **Open latest report** reopens the latest completed run for that account. Live job status, browser report IDs, and unsaved assumptions drafts last for the life of the desk process.
- To update the application, copy the updated source and run `docker compose up --build -d`. Use `docker compose logs --tail=100 gateway desk` to inspect startup.
