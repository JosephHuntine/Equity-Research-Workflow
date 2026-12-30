# Equity Research Desk

## Abstract

Equity Research Desk turns a U.S. equity ticker into a reviewable research packet and an initiation report. It combines SEC filings, dated market data, and a Python valuation model with AI-assisted research and verification. The analyst controls model assumptions, valuation weights, the investment view, and approval.

The **Analyst Research Packet** records sources, financials, calculations, and open findings. The **Published Research Report** presents material conclusions, comparisons, and supporting evidence in a format designed for PDF export.

## How it was built

```mermaid
flowchart LR
    A[Ticker] --> B[Filings and market data]
    B --> C[Python forecast and valuation]
    B --> D[Agent research and verification]
    C --> E[Research packet]
    D --> E
    E --> F[Analyst review]
    F --> G[Published report]
```

- **Keep evidence with each run.** Filing accessions, periods, units, and market dates travel with the numbers they support. The saved packet gives the analyst a basis for tracing an estimate or investigating a discrepancy.
- **Use Python for financial calculations.** Gemini proposes assumptions and drafts or reviews research. Python computes scenarios, peer multiples, DCF, reverse DCF, and sensitivities. Direct edits can be recalculated locally using a saved run.
- **Make valuation judgment visible.** The desk screens peers by business and financial fit. The analyst can override the pair, explain the choice, and assign weights to the selected valuation methods. Reverse DCF shows the margin implied by the market price.
- **Require analyst sign-off.** The fixed role sequence checks the evidence. The analyst addresses material findings and records a rating and target. The publication receipt ties that decision to the saved packet.

## Agent guardrails

Each link opens an editable Markdown prompt. Save changes before starting a fresh run. The run records the instructions and schemas used in `team/nodes/*_input.json`.

| Editable role prompt | Guardrails in brief |
| --- | --- |
| [Research Analyst](roles/research_analyst.md) | Cite the saved filing and period. Use verbatim excerpts and label interpretation as an insight. |
| [Financial Analyst](roles/financial_analyst.md) | Use registered facts and calculations. Keep the issuer, period, and units aligned. Flag gaps in the evidence. |
| [Forecast Analyst](roles/forecast_analyst.md) | Anchor drivers to filed results and reviewed evidence. Explain departures and keep bear, base, and bull assumptions in order. |
| [Investment Advisor](roles/investment_advisor.md) | Ground the provisional view in supported evidence. Explain material risks and valuation limits. The analyst owns the final rating. |
| [Strategy Manager](roles/strategy_manager.md) | Review coverage and support, request targeted revisions, and carry unresolved findings forward. |
| [Verifier](roles/verifier.md) | Match claims to the source, period, unit, and value. Flag unsupported claims and correct only what the source supports. |

Prompt edits change what a model is asked to do. Code enforces the [role sequence](integrated_desk/agents/analyst_guardrails.py), [forecast proposal checks](integrated_desk/forecast_review.py), [claim verification](integrated_desk/evidence/desk_verifier.py), and [publication gates](integrated_desk/publication.py).

## Run locally without an AI service

### 1. Install

Open a terminal in the folder containing this README. Use Python 3.12 or 3.13. In Windows PowerShell, run:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

On macOS or Linux, run `python3 -m venv .venv` and `.venv/bin/python -m pip install -r requirements.txt`. Use `.venv/bin/python` in the commands below on those systems.

### 2. Open the offline demo

```powershell
.\.venv\Scripts\python.exe -m examples.demo
.\.venv\Scripts\python.exe web_server.py --output runs/demo
```

Open [the local desk](http://127.0.0.1:8080) in your browser and click **Open latest report**. The demo uses a fictional company, price history, forecast, and call quote. Once the dependencies are installed, it needs no API keys, network data, or AI calls. Use `Ctrl+C` to stop the server.

### 3. Review, edit, and export

1. The **Research report** view shows the saved draft. Open **Analyst review** to inspect financials, forecast assumptions, evidence, and the review finding.
2. Read the prefilled rating, target, assumptions, and risks. Edit the working draft if you want to try a different decision. In **Earnings call quotes**, compare the selected quotation with the supplied transcript excerpt.
3. Select **Save review draft** to keep your edits, or **Preview draft** and **Open draft preview** to see the formatted report before approval.
4. Review the finding and its rationale. Enter the analyst name, email, approval date, and report production date. The demo prefills fictional details. Check the human certification and choose **Approve and render**. Open the result under **Published research**. In Chrome or Edge, press `Ctrl+P` and select **Save as PDF**. Select Letter paper, enable background graphics, and turn off the browser's default headers and footers.
5. To inspect an existing real run offline, launch `web_server.py` with `--output` pointing to the directory that contains the run folder. Direct numeric edits in **Forecast assumptions and valuation → Recalculate** use the saved data without a model call. For an eligible annual run, preview, sign-off, and publication also work offline.

Running `python -m examples.demo --publish` with the virtual environment's Python generates the prefilled fictional report directly. The command prints the path to its HTML.

## Start a fresh ticker run

A fresh run uses SEC EDGAR, market-data providers, and Gemini. Copy `.env.example` to `.env` and set `GOOGLE_API_KEY` and `SEC_USER_AGENT`. Use a contact name or organization and email for the SEC user agent. Add `WRDS_USERNAME` and `WRDS_PASSWORD` for entitled Compustat stock and index history, comparable profiles, and I/B/E/S estimates. Keep `.env` local.

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
.\.venv\Scripts\python.exe desk.py --check-api
.\.venv\Scripts\python.exe web_server.py
```

Enter a U.S. ticker, choose **Annual** for initiation, and select **Run research**. Review the findings before sign-off. The CLI equivalent is `python desk.py YOUR_TICKER --mode annual` using the virtual environment's Python. Quarterly mode supports quarterly research. Publication of the full initiation report requires a completed annual run and an explicit valuation policy. See the [research methodology](docs/research_methodology.md) for manual CLI inputs, peer overrides, transcript citations, and publication requirements.

## Host online

Deploy the [public live desk](docs/public-hosting.md) on Render to get an HTTPS link for a résumé or portfolio. Visitors can run their own ticker research and review it in their browser without signing in. The [invite-only hosting guide](docs/hosting.md) covers a private deployment using Docker Compose.

## Repository guide

| Path | Contents |
| --- | --- |
| [desk.py](desk.py), [web_server.py](web_server.py), [publish_report.py](publish_report.py) | Run research, open the local workspace, or publish from a saved run. |
| [roles/](roles/) | One editable `role_name.md` file per agent. |
| [integrated_desk/](integrated_desk/) | Pipeline, valuation, review, and publication. Model orchestration lives in [agents/](integrated_desk/agents/), and source and claim checks live in [evidence/](integrated_desk/evidence/). |
| [config/](config/) | Editable worksheet rules. |
| [web/](web/) | Local browser workspace and review controls. |
| [examples/](examples/) | Offline demo and example forecast assumptions. |
| [tests/](tests/) | Synthetic and mocked tests named `test_feature.py`. |
| [docs/](docs/) | Research methodology and detailed usage. |

Generated research stays in ignored `runs/` directories. Ticker runs use a `TICKER_timestamp_run-id` folder with consistent files such as `research_packet.json`, `final_report.md`, and `analyst_signoff.json`. Agent call records follow `role_attempt_input.json` and `role_attempt_output.json`. Approved editions each contain `published_report.html` and `publication_receipt.json`.

## Tests

Run `python -m unittest discover -v` from the repository root with the virtual environment's Python. Tests use synthetic data and mocked boundary calls. The [GitHub Actions workflow](.github/workflows/tests.yml) runs them on Windows and Linux with Python 3.12 and 3.13.
