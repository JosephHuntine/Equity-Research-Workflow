# Publish the live desk for résumé visitors

1. Commit and push this version of the project to a repository you control. The repository can be private. Keep `.env`, saved runs, and provider credentials out of the commit.
2. In the Render dashboard, choose **New → Blueprint** and connect the repository and branch containing `render.yaml`. Keep the service at one instance so visitors can reopen their browser sessions. [Render Blueprint setup](https://render.com/docs/infrastructure-as-code)
3. Set `GOOGLE_API_KEY` or `GEMINI_API_KEY`, along with an `SEC_USER_AGENT` containing your name or organization and a contact email. You can set those values under **Environment Variables** or save a file named `.env` under **Secret Files** on the service's Environment page. For a secret file, include only the Gemini key and SEC user agent. Environment variables take precedence over matching entries in the file. The Gemini key funds requests made by the public desk. [Render environment variables and secret files](https://render.com/docs/configure-environment-variables)
4. After deployment, open the service's `onrender.com` URL in a private browser window. Enter a U.S. ticker, select **Run research**, and confirm that you can open the resulting report and **Analyst review**. Put that URL on your résumé as **Equity Research Desk · Live project**. [Render web service URLs](https://render.com/docs/web-services)

The Blueprint uses Render's free plan. Render may take about a minute to restart an idle free service. [Render free service behavior](https://render.com/docs/free#spinning-down-on-idle)

## Public usage and saved work

- The desk starts one live research run at a time. Defaults are eight ticker starts and 30 AI chat requests per rolling 24 hours while the service process is running. Use `DESK_DAILY_RUNS` and `DESK_DAILY_CHATS` in the host environment to change them. The research pipeline can make several provider calls per ticker run. Configure quotas with your Gemini provider account for limits that persist through app restarts.
- Visitors can start two runs per browser session. A session expires after an hour of inactivity when it has no ongoing research. A restart clears the sessions and the desk's request counters. Users can download the report and research packet or print the report to PDF.
- For a custom domain, set `DESK_PUBLIC_ORIGIN` to its full HTTPS origin, including the hostname and no trailing slash, so that same-origin requests work there.
