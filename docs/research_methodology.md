# Research methodology

## How comparable companies are selected

With WRDS credentials, the desk starts from the subject's Compustat industry group and includes analyst-supplied candidates. It screens business overlap using the saved company profiles and confirms issuer identity and financial facts with SEC EDGAR. [WRDS Compustat](https://wrds-www.wharton.upenn.edu/pages/about/data-vendors/sp-global-market-intelligence/) · [SEC EDGAR filings and company facts](https://www.sec.gov/search-filings/edgar-application-programming-interfaces)

A shared business line can qualify a cross-industry candidate. For profiles with incomplete business-line coverage, the fallback requires a common market industry or SEC SIC and at least 15% overlap between filtered business-description terms. Ranking gives 35 points to shared business lines, 24 to comparable size, 12 to description overlap, eight each to industry and operating margin, seven to customer groups, four to geography, and two to regulatory topics. This is a profile-based screen. A focused issuer may be useful for a particular business line, and the analyst should review its fit before using the resulting whole-company multiple. The audit in `inputs/peer_selection.json` records the discovery cohorts, shared business lines, sources, scores, and reasons for selection or rejection.

The desk looks for a pair of distinct issuers with positive filed annual diluted EPS and unadjusted closes for the same regular trading date. Zero or one eligible issuer blocks the comparable valuation. If the larger trailing P/E exceeds three times the smaller P/E, the worksheet preserves both observations and withholds the P/E indication. The universe uses current profiles and market capitalizations and is unsuitable for historical peer backtests.

Open **Override comparable companies** to name the exact two peers and enter your rationale. The desk saves the pair and rationale for review and runs the same issuer, EPS, and common-session checks. An ineligible pair blocks the comparable valuation. For CLI runs, use `--peer-override FIRST SECOND --peer-rationale "Explain the operating fit"`.

The worksheet also estimates EV/revenue and EV/EBITDA for the same two peers. It uses a common closing date, fiscal-year-end outstanding shares, and a filing-based debt and cash bridge. EBITDA uses reported operating income plus matched D&A. The low, median, and high multiples imply a per-share range on the subject's annual financials. Separate blockers identify gaps in the EV bridge or EBITDA. A financial-sector classification or multiple listed symbols for an issuer can require a reviewed bridge.

## Operating forecast and DCF

The Forecast Analyst proposes provisional operating drivers when the annual SEC filing supplies a complete model basis. Analyst Guardrails records each rationale and anchor, checks assumption bounds and scenario ordering, and keeps the accounting bridge tied to the filing. The discount rate remains analyst judgment within a published policy range. A missing or conflicting source leaves a blocker for review.

Enter a ticker and open **Forecast assumptions and valuation**. Edit a scenario rate directly or describe changes in your own words. With a completed annual report open for the same ticker, **Recalculate** updates the preview of forecast earnings and cash flow, scenario DCF, the WACC and growth grid, and any weighted indication. The preview uses the saved snapshot and direct rate edits run locally without a model call. A base edit shifts bear and bull rates by the same percentage-point change wherever you have left those rates implicit. **Run research** applies the reviewed edits to a fresh annual run. Debt, cash, opening working capital, and diluted shares retain their filing basis.

Automation can also supply a complete assumptions file using [the synthetic assumptions template](../examples/forecast_assumptions.json).

```text
python desk.py YOUR_TICKER --mode annual --forecast-assumptions runs/analyst_assumptions.json
```

Supply debt, cash, opening operating net working capital, and diluted shares on a consistent fiscal-year-end basis. Enter currency amounts in dollars, the share count in shares, and rates as decimals. Each bear, base, and bull case has its own operating and valuation drivers. The desk saves a copy of the supplied assumptions in the run.

The model anchors revenue to a matched SEC annual fact and projects EBIT, cash taxes, depreciation and amortization, capex, operating working capital, and unlevered free cash flow. It uses a perpetual-growth terminal value and reconciles enterprise value to equity value and per-share value. The packet includes a WACC and terminal-growth grid, and reverse DCF solves for the constant operating margin implied by an eligible dated close. The model discounts from the reported fiscal year end and uses no stub-period adjustment.

A missing annual anchor or an assumption that fails Analyst Guardrails yields a blocker. The EPS and comparable valuation paths still run. The model produces estimates for analyst review and leaves the target price unset.

### Linked statements and financing

To project a linked balance sheet, cash flow statement, and debt schedule, add a `financing` array to the analyst assumptions file you pass to `--forecast-assumptions`. Include one entry per forecast year in order. The plan applies to bear, base, and bull. Use rates as decimals and enter USD amounts explicitly, including zero where applicable. A two-year example follows.

```json
{
  "financing": [
    {"interest_rate": "0.05", "borrowings": "0", "repayments": "10000000", "dividends": "0"},
    {"interest_rate": "0.05", "borrowings": "0", "repayments": "10000000", "dividends": "0"}
  ]
}
```

The opening balance uses the same SEC accession and fiscal year end as forecast revenue. The filing must supply total assets, liabilities, equity, cash, debt, net PP&E, receivables, inventory, and payables. Opening cash, debt, and operating working capital must agree with the DCF inputs. The linked model applies beginning-debt interest, year-end financing flows, and net-income and dividend movements in book equity. It holds the other asset and liability balances flat and uses cash taxes as a tax expense proxy.

A scenario with a cash shortfall stops at the affected year and records the funding gap for analyst review. The unlevered DCF discounts operating cash flows and uses opening net debt for the equity bridge. Analyst Guardrails reconciles the cash and debt roll-forwards, the projected balance sheet, and the DCF bridge. The packet, browser review, and published appendix expose the linked results. A run without a financing plan still produces its existing operating forecast and DCF when their inputs are available.

## Valuation ranges and methodology weights

The worksheet and browser compare implied per-share ranges from DCF, EV/revenue, EV/EBITDA, P/E, and capitalized earnings. The DCF endpoints use bear and bull scenarios. Enterprise-multiple endpoints use the lowest and highest observed peer multiples. The earnings methods show their downside-to-base interval. The browser marks a dated close when available and displays each method's valuation or market-data basis where recorded.

To calculate a weighted indication in the browser, tell the assumptions chat which methods to weight and why. For example, “Use DCF only while peer fit is under review.” The Desk shows the extracted weights and flags a total other than 100%. Automation can save a methodology policy under `runs/` and pass it to the CLI. This synthetic example weights DCF and EV/EBITDA:

```json
{
  "dcf": {"weight_pct": 60, "rationale": "The cash flow model captures the investment cycle."},
  "ev_ebitda": {"weight_pct": 40, "rationale": "The selected peers have comparable operating margins."}
}
```

```text
python desk.py YOUR_TICKER --valuation-policy runs/valuation_policy.json
```

Supported method IDs are `dcf`, `ev_revenue`, `ev_ebitda`, `market_comparables`, and `pro_forma`. Positive whole-percentage weights select methods and must total 100%. Omitted or zero-weight methods stay outside the calculation. Reverse DCF is a market-expectations diagnostic. The packet records the selected weights, rationales, and any unavailable methods. A blocked selected method prevents a weighted indication. Review the basis dates, peer fit, and any overlapping methodologies before using the indication as an input to a target price.

## Outputs and data sources

Each run uses a new ignored directory under `runs/`. It can start without any saved issuer research.

| Output | Contents |
| --- | --- |
| `research_packet.json` | Versioned analyst handoff with historical facts, market price provenance, default assumptions, valuation outputs, draft thesis, checked claims, review blockers, and paths to source artifacts. The browser offers a packet download. Keep the run folder for the referenced documents. |
| `inputs/stock_history.json` | Observed daily closing prices from up to 52 weeks through the saved market session, with source and cross-check against the reference close, or an explicit reason the series is unavailable. |
| `final_report.md` | Current research draft with a publication review, evidence, and the worksheet. The publication review explains outstanding claims, missing valuation inputs, and analyst sign-off. Open it in the browser, download Markdown, or print it to PDF for review. |
| `publication/<approval digest>/published_report.html` | Approved initiation report generated locally from a sealed packet and explicit analyst sign-off. The same directory contains the publication receipt. |
| `team/`, `sec_cache/`, `inputs/`, `worksheet/` | Original EDGAR responses, normalized data, source references, calculation work, and Analyst Guardrails records. |

SEC EDGAR provides filed data. With WRDS credentials, Compustat supplies the dated stock close, same-session shares, issuer profiles and S&P 500 price history. I/B/E/S supplies dated FY1 mean EPS for forward P/E. For installations without WRDS, the existing standalone closing-price lookup and optional LSEG Workspace close reader remain available. Missing sources or checks are recorded in the run.

## Analyst Guardrails review queue

New drafts and their research packets include a review queue with findings, severity, and run-relative artifact paths. The queue checks the rendered worksheet against the structured model. The output hook also recomputes the worksheet from its saved inputs and checks the final draft against its component artifacts.

The Evidence view shows claim classification, review status, original excerpts, and model inputs. It flags partial support, rejected excerpts, and unavailable citations for analyst review. The packet links the weighted valuation to selected methods and each DCF to the opening SEC revenue fact, scenario assumptions, forecast cash flows, and enterprise-to-equity bridge.

For version 2 packets, publication independently rebuilds the operating forecast, DCF, sensitivities, and weighted indication from the saved inputs. The published appendix identifies the reconciled model estimates and their calculation bases. The analyst records their own target price at sign-off.

Freshness uses the recorded research date in New York. The queue flags period ends more than 400 calendar days old for annual research or 150 for quarterly research. A reference close more than seven calendar days old, or a session that had yet to complete at the cutoff, blocks recommendation eligibility. Historical price cutoffs can therefore produce a flagged draft. The SEC conflict check compares selected facts with the same tag, unit, accession, and exact financial period. A same-session discrepancy in a saved provider price cross-check is a review item that calls for confirming the price basis.

The red-team checks ask the analyst to justify material terminal-growth sensitivity, investigate rising earnings alongside falling operating cash flow, review a material rise in debt-to-equity, and explain gaps between the base forecast and the market-implied margin. Each finding records its source basis and requires a disposition before publication. The analyst owns the assumptions and investment view.

## Analyst sign-off and published report

Use a completed annual research run with an explicit [methodology policy](#valuation-ranges-and-methodology-weights). In the browser, set the policy in **Assumptions and valuation chat** before running research. Open the completed report and select **Analyst review** to inspect the saved financials, forecast assumptions, and claim evidence. Record your dispositions and investment judgment, then use **Save review draft** to keep working or explicitly approve and render the report. The resulting HTML opens under **Published research**. The saved draft and publication receipt are separate records.

The CLI provides the same approval workflow and publication checks. These commands use the saved run and require no credentials.

```text
python publish_report.py prepare runs/YOUR_RUN_FOLDER
python publish_report.py render runs/YOUR_RUN_FOLDER
```

Between the two commands, edit `analyst_signoff.json` in that run folder. Enter the company profile, thesis, risks, rating, USD target, target horizon, assumptions rationale, and valuation rationale. Catalysts are optional. Record each review finding as `accepted_with_rationale` or `resolved` and explain your decision. Enter `analyst_name`, `analyst_email`, `approved_on`, and `produced_on`. Use YYYY-MM-DD for dates, with production on or after approval. After certifying that the investment views reflect your judgment, set `approved` to `true`. The template records the packet digest. Existing `analyst_review.md` notes can serve as the working draft for the sign-off.

### Thesis and catalyst tracking

In **Analyst review**, use **Add thesis** to record a statement, its financial implication, and a measurable test. For example, set operating margin to **at least 18%** for the annual period ending **2028-06-30**. Enter percentages as percentage points, such as `18` for 18%, and monetary thresholds in full USD or USD per share as labeled. Link supporting claims from the current research packet and set the thesis status yourself.

Use **Add catalyst** to link an event to a tracked thesis. Save the expected effect and an estimated date when available. Both records persist when you save the review draft and freeze in the publication receipt at sign-off. Published reports include the test, status, linked evidence, and catalyst. Text-only entries from earlier sign-offs remain readable.

The renderer requires passed research and worksheet checks, a dated market close, and a completed weighted valuation. A blocking finding must be resolved through the underlying research workflow. Older runs that predate worksheet reconciliation require a fresh run for publication. Preparing a sign-off template also lists any current publication blockers.

The published report includes an executive page, stock performance, historical financials, industry and competitive positioning, forecast, valuation, risks, and source references. The dashboard uses the dated reference close and annual SEC facts for market capitalization and enterprise value proxies and for P/E, EV/revenue, and EV/EBITDA. The bridge uses fiscal-year-end shares and balance-sheet inputs. Multiple listed share classes and missing inputs can block these metrics independently of peer selection. The dashboard evidence appendix records sources, dates, calculation bases, and field-level blockers.

The report pairs the company and investment overview with key financial data and risks. The valuation chart labels each method's low, mid, and high estimates alongside the reference close. Mid is the modeled central estimate. For methods with two modeled points, the base estimate appears as both mid and high. The appendix holds detailed cash-flow schedules and sensitivities. Analyst Guardrails summarizes automated checks and finding dispositions. The report ends with the named analyst's certification.

To include up to two earnings call quotations, open **Analyst review → Earnings call quotes**. Enter the exact words, the speaker and title, the call date, the transcript URL, and a locator such as the timestamp or Q&A section. Paste the containing transcript passage into **Transcript excerpt with surrounding context**. The desk checks that the quote appears verbatim in the supplied passage and seals the entries with the analyst decision. Review the transcript yourself to confirm the speaker, passage, and attribution. The PDF prints the selected quote and attribution. For CLI sign-off, use `earnings_call_quotes` with the fields `quote`, `transcript_excerpt`, `speaker`, `call_date`, `source_url`, and `locator`.

Compustat Security Daily and Index Daily supply the stock and S&P 500 price history via WRDS. The comparison rebases the series to 100 at the first shared close, marks quarter ends, and shows calendar YTD from the previous year-end close when present. It excludes dividends. The final stock observation must reconcile with the saved reference close. The cover also shows same-session market cap, forward P/E, P/Book and net debt to equity, with input dates in the sources appendix. The browser's **Print / Save as PDF** command exports the report. The receipt seals the analyst details, certification decision, and report digest.

## Limits and roadmap

The supported workflow is U.S. ticker research using available domestic filing forms and a general EPS-based model. The operating forecast and simplified linked statements cover general operating companies. Coverage depends on filing completeness, market data, and model availability. Industry coverage describes the saved classification and peer fit.

1. Broaden claim-level verification and red-team checks.
2. Compare new earnings against the prior model and tracked thesis outcomes. Extend peer controls and add sector-specific valuation modules as coverage expands.
