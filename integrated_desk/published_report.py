"""Deterministic, print-ready initiation report from a packet and analyst decision."""
from collections import Counter
from datetime import date
from decimal import Decimal
from html import escape
from urllib.parse import urlsplit

from .dashboard import LABELS
from .publication import CERTIFICATION
from .thesis_tracking import METRICS, supporting_claims


STYLE = """
:root { color: #15253a; background: #e9eef3; font: 15px/1.48 system-ui, sans-serif; }
* { box-sizing: border-box; }
body { margin: 0 auto; max-width: 970px; padding: 28px; }
section { background: white; border-top: 4px solid #17334e; margin: 0 0 22px; padding: 36px; }
header { color: #3a5a50; letter-spacing: .08em; font-size: .8rem; font-weight: 700; }
.draft { background: #fff1d6; color: #643801; padding: .65rem .8rem; margin: 0 0 1rem; }
h1, h2, h3 { margin: 0 0 .45rem; line-height: 1.1; }
h1 { font: 700 clamp(2.4rem, 7vw, 4.6rem)/1.05 Georgia, serif; }
h2 { color: #17334e; font: 700 1.95rem/1.1 Georgia, serif; margin-bottom: 1rem; }
h3 { font-size: 1rem; margin-top: 1.3rem; }
p, ul { margin: .5rem 0 1rem; white-space: pre-line; }
li { margin-bottom: .4rem; }
a { color: #185940; }
.muted, footer { color: #3e5c52; font-size: .87rem; }
.metrics { display: grid; grid-template-columns: repeat(auto-fit, minmax(130px, 1fr)); gap: 10px; margin: 1.7rem 0; }
.metric { background: #edf2f7; padding: 10px 14px; border-top: 2px solid #386681; }
.metric:first-child, .metric:nth-child(2) { background: #17334e; border-color: #6a9e88; color: white; }
.metric strong { display: block; font-size: 1.35rem; }
.market-strip { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: .4rem .9rem; margin: .7rem 0; }
.market-strip div { border-bottom: 1px solid #d7e4df; padding: .2rem 0; }
.market-strip dt { color: #3e5c52; font-size: .82rem; }
.market-strip dd { margin: 0; font-weight: 650; font-variant-numeric: tabular-nums; }
.dashboard-notes { margin: .35rem 0 .75rem; }
.editorial-columns { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 1.15rem; }
.editorial-columns > div + div { border-left: 1px solid #b7c8d5; padding-left: 1.2rem; }
.cover-narrative { overflow-wrap: anywhere; }
.cover-data .price-figure { margin-top: .65rem; }
.cover-data figure, .cover-data table { margin-inline: 0; }
.cover-data table { font-size: .91rem; margin-bottom: .35rem; }
.cover-data table caption { color: #17334e; font-size: 1rem; }
.cover-data td:nth-child(n+2), .cover-data th:nth-child(n+2) { text-align: right; white-space: nowrap; }
.byline { display: flex; flex-wrap: wrap; gap: .2rem 1rem; border-block: 1px solid #b7c8d5;
  padding: .45rem 0; margin: .65rem 0; color: #334b60; overflow-wrap: anywhere; }
.figure-source { margin: .35rem 0 .65rem; color: #405c70; font-size: .83rem; }
.certification { border-top: 2px solid #17334e; margin-top: 1.2rem; padding-top: .65rem; }
.certification h2 { font-size: 1.42rem; }
.certification p { margin-bottom: .6rem; overflow-wrap: anywhere; }
table { width: 100%; border-collapse: collapse; margin: .6rem 0 1.2rem; font-variant-numeric: tabular-nums; }
caption { text-align: left; font-weight: 650; padding: .4rem 0; }
th, td { text-align: left; padding: .48rem .55rem; border-bottom: 1px solid #d7e4df; vertical-align: top; overflow-wrap: anywhere; }
th { background: #e9eff5; color: #17334e; }
tbody tr:nth-child(even) { background: #f6f8fa; }
.scroll { overflow-x: auto; }
.range { height: 10px; position: relative; background: #eaf0ed; margin: .32rem 4px .72rem; }
.range span { position: absolute; top: 0; height: 100%; background: #6a9e88; }
.range i, .range b { position: absolute; top: -2px; height: 14px; transform: translateX(-50%); }
.range i { border-left: 3px solid #15533d; }
.range b { border-left: 2px dashed #995911; }
.range .end { position: absolute; width: 8px; height: 8px; top: 1px; border-radius: 50%;
  transform: translateX(-50%); background: #15533d; }
.range-values { display: grid; grid-template-columns: repeat(3, 1fr); gap: .5rem;
  color: #334b60; font-variant-numeric: tabular-nums; font-size: .86rem; }
.valuation-axis { display: flex; justify-content: space-between; gap: .6rem; margin: .45rem 4px 0; }
.source { overflow-wrap: anywhere; }
.price-figure { margin: .7rem 0 1rem; }
.price-plot { position: relative; height: 7rem; border-bottom: 1px solid #9ab5a9;
  background: repeating-linear-gradient(to bottom, #fff 0, #fff calc(25% - 1px), #e0ebe6 calc(25% - 1px), #e0ebe6 25%); }
.price-plot span { position: absolute; inset: 0; }
.price-plot .fill { background: #e1efe8; }
.price-plot .line { background: #24654f; }
.price-plot .benchmark { background: #995911; }
.price-plot .baseline { height: 0; border-top: 1px dashed #9ab5a9; }
.chart-frame { display: grid; grid-template-columns: 2.8rem 1fr; }
.chart-scale { display: flex; flex-direction: column; justify-content: space-between; font-variant-numeric: tabular-nums; }
.chart-legend { display: flex; flex-wrap: wrap; gap: .3rem 1.1rem; margin: .25rem 0 .5rem; }
.chart-legend b { border-left: .65rem solid #24654f; padding-left: .4rem; }
.chart-legend b + b { border-color: #995911; }
.chart-dates { margin-left: 2.8rem; }
.chart-ticks { position: relative; height: 1.05rem; margin-left: 2.8rem; font-size: .67rem; color: #334b60; }
.chart-ticks span { position: absolute; top: .12rem; transform: translateX(-50%); white-space: nowrap; }
.chart-ticks .start-tick { transform: none; }
.price-plot .quarter-tick { position: absolute; height: 100%; border-left: 1px dotted #bdcbd6; }
.price-plot .ytd-tick { border-left: 1px dashed #658298; }
.call-interpretation { font-size: .88rem; line-height: 1.35; margin: .25rem 0; }
.call-excerpt { margin: .7rem 0 1.1rem; break-inside: avoid; }
.call-excerpt .call-quote { padding: .85rem 1rem; }
.findings-table table, .methodology-table table { table-layout: fixed; }
.findings-table th:nth-child(1) { width: 40%; }
.findings-table th:nth-child(2) { width: 21%; }
.findings-table th:nth-child(3) { width: 39%; }
.methodology-table th:nth-child(1) { width: 22%; }
.methodology-table th:nth-child(2) { width: 10%; }
.methodology-table th:nth-child(3) { width: 14%; }
.methodology-table th:nth-child(4) { width: 17%; }
.methodology-table td:nth-child(3), .methodology-table td:nth-child(4) { white-space: nowrap; }
.price-labels { display: flex; justify-content: space-between; gap: .4rem; font-variant-numeric: tabular-nums; }
.thesis-detail { border-left: 3px solid #44816c; padding-left: 12px; margin: .85rem 0; }
.thesis-detail h3 { margin-top: 0; }
.call-quote { margin: .65rem 0; padding: .65rem .85rem; border-left: 3px solid #386681; background: #edf2f7; }
.call-quote blockquote { margin: 0 0 .4rem; font: 1.12rem/1.4 Georgia, serif; white-space: pre-line; }
.forecast-bars { margin: .65rem 0 1rem; }
.forecast-bar { display: grid; grid-template-columns: 3rem 1fr 7rem; align-items: center; gap: .6rem; margin-top: .3rem; }
.forecast-bar strong { text-align: right; font-variant-numeric: tabular-nums; }
.bar-track { position: relative; height: .72rem; background: #e9eff5; }
.bar-track i, .bar-track b { position: absolute; height: 100%; }
.bar-track i { background: #43816b; }
.bar-track i.negative { background: #a46331; }
.bar-track b { border-left: 1px solid #17334e; }
.verification { border-top: 1px solid #b7c8d5; margin-top: 1rem; }
.subsection-title { border-top: 1px solid #b7c8d5; margin-top: 1.25rem; padding-top: .9rem; }
@media screen and (max-width: 600px) {
  body { padding: 10px; } section { padding: 18px; }
  .editorial-columns { display: block; }
  .editorial-columns > div + div { border-left: 0; padding-left: 0; }
}
@media print {
  @page {
    size: Letter; margin: .48in .54in .55in;
    @bottom-left { content: "Equity Research Desk"; color: #3e5c52; font: 8pt system-ui, sans-serif; }
    @bottom-right { content: "Page " counter(page) " of " counter(pages); color: #3e5c52; font: 8pt system-ui, sans-serif; }
  }
  :root { background: white; font-size: 10pt; print-color-adjust: exact; }
  body, section { padding: 0; margin: 0; max-width: none; }
  section { padding-top: .18in; break-before: page; }
  section:first-of-type { break-before: auto; }
  h1 { font-size: 34pt; }
  .dashboard { line-height: 1.35; }
  .dashboard h3 { margin-top: .65rem; }
  .dashboard p, .dashboard ul { margin-bottom: .65rem; }
  .dashboard .metrics { margin: .55rem 0; }
  .dashboard .metric { padding: 6pt 7pt; font-size: .9rem; }
  .dashboard .price-plot { height: 6rem; }
  .dashboard .editorial-columns { break-inside: avoid; }
  .dashboard h1 { overflow-wrap: anywhere; }
  .cover-narrative { font-size: .97rem; line-height: 1.32; }
  .dashboard li { margin-bottom: .2rem; }
  tr, .metric, .method, .call-quote, .forecast-bars, .certification, .model-bridge { break-inside: avoid; }
  th, td { padding: .38rem .43rem; overflow-wrap: break-word; }
  caption { break-after: avoid; }
  thead { display: table-header-group; }
  h2, h3 { break-after: avoid; }
  .scroll { overflow: visible; }
  .price-figure { break-inside: avoid; }
}
"""


def e(value):
    return escape(str(value))


def fmt(value, places=2):
    return f'{Decimal(str(value)):,.{places}f}' if value is not None else 'Unavailable'


def amount(value):
    return f'${fmt(value)}' if value is not None else 'Unavailable'


def dollar_scale(values):
    return (10**6, 'USD m', 1) if max((abs(Decimal(str(value))) for value in values), default=0) >= 10**6 else (1, 'USD', 2)


def dashboard_value(record):
    if record.get('blocker') or 'value' not in record:
        return 'Unavailable'
    value, unit = record['value'], record['unit']
    if unit == 'multiple':
        return f'{fmt(value, 1)}×'
    if unit == 'percent':
        return percent(value)
    if unit == 'USD/share':
        return f'{amount(value["low"])} to {amount(value["high"])}'
    if unit == 'USD':
        value = Decimal(value)
        for scale, suffix in ((12, 'T'), (9, 'B'), (6, 'M')):
            if value >= 10 ** scale:
                return f'${fmt(value / 10 ** scale, 2)}{suffix}'
        return amount(value)
    return value


def dashboard_sources(records):
    if not records:
        return '<h3 id="dashboard-sources">Dashboard evidence and availability</h3><p>Market metrics are unavailable in this packet.</p>'
    entries = []
    for key, label in LABELS.items():
        record = records.get(key, {})
        detail = e(record.get('blocker') or 'No saved observation.')
        if 'value' in record:
            refs = dict.fromkeys((row.get('url'), row.get('accn') or row.get('source') or row.get('artifact'))
                                 for row in record['sources'])
            links = ', '.join(link(url, title) for url, title in refs if title)
            detail = (f'{e(record["claim_type"])} · {e(record["as_of"])}. {e(record["basis"])} {links}')
            if key == 'price_range':
                inputs = record['inputs']
                detail += (f' Window {e(inputs["start"])} to {e(inputs["end"])}. '
                           f'Low on {e(inputs["low_date"])}. High on {e(inputs["high_date"])}.')
            elif period_end := record['inputs'].get('period_end'):
                if estimate_date := record['inputs'].get('estimate_date'):
                    detail += (f' Consensus as of {e(estimate_date)} for FY ending {e(period_end)}'
                               f' ({e(record["inputs"]["analyst_count"])} estimates).')
                else:
                    detail += f' Input date {e(period_end)}.'
        entries.append(f'<li><strong>{e(label)}</strong> · {detail}</li>')
    return '<h3 id="dashboard-sources">Dashboard evidence and availability</h3><ul>' + ''.join(entries) + '</ul>'


def excerpt(value, limit):
    text = ' '.join(value.split())
    return text if len(text) <= limit else text[:limit + 1].rsplit(' ', 1)[0][:limit] + '…'


def percent(value):
    return f'{Decimal(str(value)):.2%}' if value is not None else 'Unavailable'


def list_html(items):
    return '<ul>' + ''.join(f'<li>{e(item)}</li>' for item in items) + '</ul>'


def table(caption, headers, rows):
    headings = ''.join(f'<th scope="col">{e(label)}</th>' for label in headers)
    body = ''.join('<tr>' + ''.join(f'<td>{e(cell)}</td>' for cell in row) + '</tr>' for row in rows)
    return (f'<div class="scroll"><table><caption>{e(caption)}</caption><thead><tr>{headings}</tr></thead>'
            f'<tbody>{body}</tbody></table></div>')


def link(url, label):
    if url == 'https://wrds-www.wharton.upenn.edu/pages/about/data-vendors/ibes/':
        from .wrds_market import ESTIMATES_URL
        url = ESTIMATES_URL
    parsed = urlsplit(url or '')
    if parsed.scheme == 'https' and parsed.hostname and not parsed.username:
        return f'<a href="{e(url)}">{e(label)}</a>'
    return e(label)


def page(title, content):
    return f'<section><h2>{e(title)}</h2>{content}</section>'


def thesis_tracking(decision, packet):
    theses = {item['id']: item for item in decision['investment_thesis'] if isinstance(item, dict)}
    catalysts = decision['catalysts']
    if not theses and not catalysts:
        return ''
    evidence = supporting_claims(packet)
    sources = {}
    details = []
    if theses:
        details.append('<h3>Thesis tracking · Analyst judgment</h3>')
    for item in theses.values():
        outcome = item['expected_outcome']
        metric, unit = METRICS.get(outcome['metric'], ('', ''))
        target = e(outcome['target'])
        units = '%' if unit == '%' else ' ' + e(unit)
        refs = []
        for claim_id in item['evidence_ids']:
            if claim_id not in sources:
                sources[claim_id] = len(sources) + 1
            index = sources[claim_id]
            refs.append(f'<a href="#thesis-evidence-{index}">Evidence {index}</a>')
        details.append(
            f'<article class="thesis-detail"><h3>{e(item["title"])}</h3><p>{e(item["statement"])}</p>'
            f'<p><strong>Status</strong> · {e(item["status"])}</p>'
            f'<p><strong>Financial implication</strong> · {e(item["financial_implication"])}</p>'
            + (f'<p><strong>Test</strong> · {e(metric)} {e(outcome["operator"])} {target}{units} '
               f'· {e(outcome["period_kind"])} period ending {e(outcome["period_end"])}</p>'
               if all(outcome.values()) else '<p>Thesis test pending.</p>')
            + (f'<p class="muted">{" · ".join(refs)}</p>' if refs else '') + '</article>'
        )
    if catalysts:
        details.append('<h3>Catalysts · Analyst judgment</h3>')
        for item in catalysts:
            if not isinstance(item, dict):
                details.append(f'<p>{e(item)}</p>')
                continue
            title = theses.get(item['thesis_id'], {}).get('title') or 'Pending'
            timing = item['expected_date'] or 'Timing pending'
            details.append(
                f'<article class="thesis-detail"><strong>{e(item["event"])}</strong>'
                f'<p class="muted">{e(timing)} · Linked thesis {e(title)}</p>'
                f'<p>{e(item["expected_effect"])}</p></article>'
            )
    if sources:
        details.append('<h3>Evidence linked to investment theses</h3><ol>')
        for claim_id, index in sources.items():
            claim = evidence[claim_id]
            citations = {}
            for source in claim.get('evidence', []):
                accession = source.get('filing') or source.get('accession') or source.get('source_id')
                if accession:
                    urls = source.get('source_urls') or []
                    label = ' · '.join(str(value) for value in (accession, source.get('period_end')) if value)
                    citations[label] = link(urls[0] if urls else source.get('source_url'), label)
            detail = f'<p class="muted">{" · ".join(citations.values())}</p>' if citations else ''
            details.append(f'<li id="thesis-evidence-{index}">{e(claim["status"])} · {e(claim["text"])}{detail}</li>')
        details.append('</ol>')
    return ''.join(details)


def chart_line(points, css_class):
    upper = ','.join(f'{x:.2f}% {y-Decimal(".75"):.2f}%' for x, y in points)
    lower = ','.join(f'{x:.2f}% {y+Decimal(".75"):.2f}%' for x, y in reversed(points))
    return f'<span class="{css_class}" style="clip-path:polygon({upper},{lower})"></span>'


def benchmark_ticks(stock, prices, index, x):
    dates = [date.fromisoformat(day) for day, _ in stock]
    ytd_start = next((i for i in range(len(dates) - 2, -1, -1) if dates[i].year < dates[-1].year), None)
    quarters = []
    for i, (day, following) in enumerate(zip(dates, dates[1:])):
        if (day.year, (day.month - 1) // 3) != (following.year, (following.month - 1) // 3):
            quarters.append(i)
    markers = [*quarters, len(dates) - 1]
    lines = ''.join(f'<i class="quarter-tick{" ytd-tick" if i in (ytd_start, len(dates)-1) else ""}" '
                    f'style="left:{x[i]:.3f}%"></i>' for i in markers)
    labels = ''.join(f'<span{" class=\"start-tick\"" if x[i] < 12 else ""} style="left:{x[i]:.3f}%">'
                     f'{"YTD base" if i == ytd_start else dates[i].strftime("%b %d")}</span>'
                     for i in quarters if x[i] < 94)
    ytd = ''
    if ytd_start is not None:
        ytd = (f'<p class="figure-source">YTD {dates[ytd_start]} to {dates[-1]} · Stock '
               + percent(prices[-1] / prices[ytd_start] - 1) + ' · S&amp;P 500 '
               + percent(index[-1] / index[ytd_start] - 1) + '.</p>')
    return lines, f'<div class="chart-ticks muted">{labels}</div>' if labels else '', ytd


def relative_performance(data, ticker):
    benchmark = data.get('benchmark') or {}
    index_prices = {row['date']: Decimal(row['close']) for row in benchmark.get('prices', [])}
    stock = [(row['date'], Decimal(row['close'])) for row in data['prices'] if row['date'] in index_prices]
    if len(stock) < 2 or stock[0][0] != data['prices'][0]['date'] or stock[-1][0] != data['prices'][-1]['date']:
        return ''
    first, last = date.fromisoformat(stock[0][0]), date.fromisoformat(stock[-1][0])
    span = (last - first).days
    prices = [price / stock[0][1] * 100 for _, price in stock]
    index = [index_prices[day] / index_prices[stock[0][0]] * 100 for day, _ in stock]
    low = min(*prices, *index).to_integral_value(rounding='ROUND_FLOOR') - 1
    high = max(*prices, *index).to_integral_value(rounding='ROUND_CEILING') + 1
    x = [Decimal((date.fromisoformat(day) - first).days) / span * 100 for day, _ in stock]
    lines = ''.join(chart_line([(day, 5 + 90 * (high - value) / (high - low))
                                for day, value in zip(x, values, strict=True)], css_class)
                    for values, css_class in ((index, 'benchmark'), (prices, 'line')))
    baseline = 5 + 90 * (high - 100) / (high - low)
    name = benchmark.get('name') or 'S&P 500'
    ticks, labels, ytd = benchmark_ticks(stock, prices, index, x)
    return (
        '<figure class="price-figure"><figcaption><strong>Stock performance versus benchmark</strong> · '
        f'Price index, first shared close = 100 · {len(stock)} matched observations</figcaption>'
        f'<div class="chart-legend"><b>{e(ticker)} {e(percent(prices[-1] / 100 - 1))}</b>'
        f'<b>{e(name)} {e(percent(index[-1] / 100 - 1))}</b></div>'
        '<div class="chart-frame" aria-hidden="true">'
        f'<div class="chart-scale muted"><span>{high}</span><span>{low}</span></div>'
        f'<div class="price-plot">{ticks}<span class="baseline" style="top:{baseline:.3f}%"></span>{lines}</div></div>'
        + labels +
        f'<div class="chart-dates price-labels muted"><span>{first}</span><span>{last}</span></div>'
        + ytd +
        '<p class="figure-source">Price performance excludes dividends. Sources: '
        f'{link(data.get("source_url"), ticker + " daily closes")} ({e(data["provider"])}) · '
        f'{link(benchmark.get("source_url"), name + " index closes")} '
        f'({e(benchmark.get("provider") or "saved benchmark series")}).</p></figure>'
    )


def performance(history_data, ticker):
    data = history_data or {}
    prices = data.get('prices')
    if not prices:
        reason = data.get('blocker', 'The saved packet has no stock price series.')
        return f'<h3>Stock performance</h3><p class="muted">{e(reason)}</p>'
    if comparison := relative_performance(data, ticker):
        return comparison
    observations = [(date.fromisoformat(row['date']), Decimal(row['close'])) for row in prices]
    first, last = observations[0], observations[-1]
    low, high = min(price for _, price in observations), max(price for _, price in observations)
    span = (last[0] - first[0]).days
    if span <= 0:
        return '<p class="muted">Stock performance requires at least two dated closes.</p>'
    coordinates = [
        (Decimal((day-first[0]).days) / span * 100, Decimal(50) if low == high else 6 + (high-price) / (high-low) * 88)
        for day, price in observations
    ]
    points = ','.join(f'{x:.2f}% {y:.2f}%' for x, y in coordinates)
    benchmark_note = (data.get('benchmark') or {}).get('blocker') or 'The saved run has no comparable benchmark series.'
    change = last[1] / first[1] - 1
    return (
        '<figure class="price-figure"><figcaption><strong>Stock performance</strong> · '
        f'Price change {e(percent(change))} · observed close range {e(amount(low))}–{e(amount(high))}</figcaption>'
        '<div class="price-plot" aria-hidden="true">'
        f'<span class="fill" style="clip-path:polygon({points},100% 100%,0 100%)"></span>'
        f'{chart_line(coordinates, "line")}</div>'
        f'<div class="price-labels muted"><span>{e(first[0])} · {e(amount(first[1]))}</span>'
        f'<span>{e(last[0])} · {e(amount(last[1]))}</span></div>'
        f'<p class="figure-source">{e(data["basis"])} · {link(data.get("source_url"), data["provider"])}. '
        f'{e(benchmark_note)}</p></figure>'
    )


def industry_coverage(selection, commentary):
    subject = selection.get('subject') or {}
    context = ''
    if override := selection.get('analyst_override'):
        context += f'<h3>Analyst peer selection</h3><p>{e(override["rationale"])}</p>'
    rows = []
    for ticker in selection.get('selected', []):
        peer = selection.get('candidates', {}).get(ticker, {})
        profile = peer.get('profile', {})
        shared = peer.get('shared_business_lines', [])
        differences = sorted(set(profile.get('business_lines', [])) - set(shared))
        customers = sorted(set(subject.get('customer_groups', [])) & set(profile.get('customer_groups', [])))
        overlap_text = ('Shared: ' + ', '.join(shared) + '.' if shared else
                        peer.get('qualification') or 'See peer audit.')
        if customers:
            overlap_text += ' Shared customers: ' + ', '.join(customers) + '.'
        if differences:
            overlap_text += ' Other exposure: ' + ', '.join(differences) + '.'
        if note := commentary.get(ticker):
            overlap_text = note
        rows.append((ticker, profile.get('industry') or profile.get('sic_description') or 'Unavailable',
                     overlap_text,
                     fmt(peer.get('score'))))
    if rows:
        context += table('Selected comparable businesses', ('Issuer', 'Industry', 'Business overlap', 'Score / 100'), rows)
    elif reason := selection.get('blocker'):
        context += f'<p>{e(reason)}</p>'
    if rows:
        context += ('<p class="figure-source">Source: company profiles and SEC classifications. '
                    f'{link(selection.get("industry_source"), "Industry data")}. '
                    'Similarity scores measure business fit and do not imply equivalent revenue mix.</p>')
    return context


def key_financial_data(facts, market_records):
    labels = {'revenue': 'Revenue', 'operating_income': 'Operating income', 'net_income': 'Net income',
              'diluted_eps': 'Diluted EPS', 'operating_cash_flow': 'Operating cash flow', 'capex': 'Cash capex'}
    sources = {}
    rows = []
    concepts = facts.get('concepts', {})
    dollars = dollar_scale(row['val'] for key in labels if key != 'diluted_eps'
                           for period in ('current', 'prior') if (row := concepts.get(key, {}).get(period)))
    for key, label in labels.items():
        concept = concepts.get(key, {})
        current, prior = (concept.get(period) for period in ('current', 'prior'))
        if not (current or prior):
            continue
        for row in filter(None, (current, prior)):
            sources[row['accn']] = row.get('filing_url')
        scale, unit, places = (1, 'USD/share', 2) if key == 'diluted_eps' else dollars
        comparable = all(row and row.get('start') for row in (current, prior)) and current['unit'] == prior['unit']
        change = (percent(Decimal(str(current['val'])) / Decimal(str(prior['val'])) - 1)
                  if comparable and Decimal(str(prior['val'])) > 0 else '—')
        latest = fmt(Decimal(str(current['val'])) / scale, places) if current else '—'
        rows.append((f'{label} ({unit})', latest, change))
    if not rows:
        rows = [('Annual statement data unavailable', '—', '—')]
    rows.extend((LABELS[key], dashboard_value(market_records.get(key, {})), '—')
                for key in ('market_cap', 'net_debt_equity', 'forward_pe', 'price_book'))
    return table('Key financial data', ('Metric', 'Latest', 'YoY'), rows), sources


def forecast(packet):
    model = packet['forecasts'].get('operating_forecast') or {}
    scenarios = model.get('scenarios', {})
    endpoints = [(case, scenarios[case][-1]) for case in ('bear', 'base', 'bull') if scenarios.get(case)]
    if not endpoints:
        return '<p>Operating forecast unavailable in the saved packet.</p>'
    drivers = (packet['assumptions'].get('operating_model') or {}).get('scenarios', {})
    values = [Decimal(str(row['unlevered_free_cash_flow'])) for _, row in endpoints]
    scale, unit, places = dollar_scale(row['revenue'] for _, row in endpoints)
    low, high = min(0, *values), max(0, *values)
    span = high - low or 1
    zero = -low / span * 100
    bars = []
    for (case, _), value in zip(endpoints, values, strict=True):
        position = (value - low) / span * 100
        tone = 'negative' if value < 0 else 'positive'
        bars.append(f'<div class="forecast-bar"><span>{e(case.title())}</span>'
                    '<div class="bar-track" aria-hidden="true">'
                    f'<i class="{tone}" style="left:{min(zero, position):.3f}%;width:{abs(position-zero):.3f}%"></i>'
                    f'<b style="left:{zero:.3f}%"></b></div><strong>{e(fmt(value / scale, places))}</strong></div>')
    rows = [(case.title(), row['year'], *(fmt(Decimal(str(row[field])) / scale, places)
             for field in ('revenue', 'operating_income')),
             *(percent(drivers.get(case, {}).get(key)) for key in ('revenue_growth', 'operating_margin')))
            for case, row in endpoints]
    return ('<figure class="forecast-bars"><figcaption><strong>Unlevered free cash flow</strong> · '
            f'Final forecast year · {unit}</figcaption>' + ''.join(bars) + '</figure>'
            + table('Final-year comparison · Analyst Estimate and Analyst Assumption',
                    ('Scenario', 'Year', f'Revenue ({unit})', f'EBIT ({unit})', 'Revenue growth', 'Operating margin'), rows)
            + '<p class="figure-source">Source: saved operating model. Estimates use the filed annual starting point '
              'and the analyst scenario inputs. <a href="#filing-sources">See filing accessions.</a></p>')


def linked_statement_appendix(linked, sources):
    if reason := linked.get('blocker'):
        return f'<h3>Linked statements</h3><p>{e(reason)}</p>'
    if not linked:
        return ''
    opening = linked['opening_balance']
    accession = opening['accession']
    sources[accession] = opening['sources']['assets'][0]['filing_url']
    out = (f'<h3>Linked statements and debt schedule</h3><p>Opening balance at {e(opening["period_end"])} '
           f'· {link(sources[accession], accession)}</p>' + list_html(linked['basis']))
    rows = []
    debt_rows = []
    for case, projection in linked['scenarios'].items():
        for row in projection['rows']:
            prefix = (case.title(), row['year'])
            balance, income, cash, debt = (row[key] for key in ('balance_sheet', 'income_statement', 'cash_flow', 'debt_schedule'))
            rows.append((*prefix, *(fmt(value, 0) for value in (
                income['net_income'], cash['operating_cash_flow'], cash['investing_cash_flow'],
                cash['financing_cash_flow'], balance['cash'], balance['assets'], balance['liabilities'], balance['equity']))))
            debt_rows.append((*prefix, *(fmt(debt[key], 0) for key in (
                'beginning_debt', 'borrowings', 'repayments', 'interest', 'dividends', 'ending_debt'))))
        if reason := projection.get('blocker'):
            gap = f' Funding gap {amount(projection["funding_gap"])}.' if 'funding_gap' in projection else ''
            out += f'<p>{e(case.title())} year {projection["blocked_year"]}. {e(reason)}{e(gap)}</p>'
    if rows:
        out += table('Analyst Estimate · linked statement totals in USD',
                     ('Case', 'Year', 'Net income', 'Operating cash', 'Investing cash', 'Financing cash',
                      'Ending cash', 'Assets', 'Liabilities', 'Equity'), rows)
        out += table('Analyst Assumption and Analyst Estimate · debt and distribution schedule in USD',
                     ('Case', 'Year', 'Opening debt', 'Borrowings', 'Repayments', 'Interest', 'Dividends', 'Ending debt'),
                     debt_rows)
    return out


def statement_appendix(facts, valuation, model, sources, *, is_draft=False):
    labels = {'long_term_debt': 'Long-term debt', 'current_debt': 'Current debt',
              'diluted_eps': 'Diluted EPS', 'capex': 'Cash capex'}
    groups = {}
    for key, concept in facts.get('concepts', {}).items():
        for period in ('current', 'prior'):
            if row := concept.get(period):
                identity = (row.get('start'), row['end'], row['accn'])
                sources[row['accn']] = row.get('filing_url')
                groups.setdefault(identity, []).append((
                    labels.get(key, key.replace('_', ' ').capitalize()),
                    fmt(row['val'], 2 if key == 'diluted_eps' else 0), row['unit'], row.get('tag') or '—'))
    content = ('<p>Reported observations extracted from the saved annual filings.</p>' if groups
               else '<p>Annual statement observations are unavailable in the saved packet.</p>')
    for (start, end, accession), rows in groups.items():
        period = f'{start} to {end}' if start else f'As of {end}'
        content += table(f'{period} · SEC accession {accession}', ('Metric', 'Reported value', 'Unit', 'XBRL tag'), rows)

    if model:
        forecast_values = model.get('scenarios', {})
        scale, unit, places = dollar_scale(row['revenue'] for rows in forecast_values.values()
                                          for row in rows if row.get('revenue') is not None)
        cash_fields = ('revenue', 'operating_income', 'cash_taxes', 'depreciation_and_amortization', 'capex',
                       'change_in_operating_nwc', 'unlevered_free_cash_flow', 'discounted_ufcf')
        forecast_rows = [
            (case.title(), row['year'], *(fmt(Decimal(str(row[field])) / scale, places) if row.get(field) is not None
                                        else '—' for field in cash_fields))
            for case in ('bear', 'base', 'bull') for row in forecast_values.get(case, [])
        ]
        content += table(f'Analyst Estimate · unlevered cash flow schedule ({unit})',
                         ('Case', 'Year', 'Revenue', 'EBIT', 'Cash taxes', 'D&A', 'Capex', 'Δ NWC', 'UFCF', 'PV UFCF'),
                         forecast_rows)
        limitations = [('DCF outputs are scenario estimates.'
                        if not is_draft and note == 'DCF is a scenario estimate with pending analyst approval.' else note)
                       for note in model.get('limitations', [])]
        if limitations:
            content += list_html(limitations)
    bridge = valuation.get('dcf', {})
    if bridge:
        bridge_fields = [('PV of forecast UFCF', 'discounted_forecast_ufcf'), ('PV of terminal value', 'discounted_terminal_value'),
                         ('Enterprise value', 'enterprise_value'), ('Net debt', 'net_debt'), ('Equity value', 'equity_value'),
                         ('Diluted shares', 'diluted_shares'), ('Implied USD/share', 'implied_price')]
        cases = [case for case in ('bear', 'base', 'bull') if case in bridge]
        content += '<div class="model-bridge">' + table('Analyst Estimate · DCF equity bridge, USD unless noted',
                         ('Metric', *(case.title() for case in cases)),
                         [(label, *(fmt(bridge[case].get(key), 2 if key == 'implied_price' else 0) for case in cases))
                          for label, key in bridge_fields])
        for case in cases:
            if reason := bridge[case].get('blocker'):
                content += f'<p class="muted">{e(case.title())} DCF unavailable. {e(reason)}</p>'
        content += '</div>'
    return content


def peer_appendix(selection, valuation, sources):
    market = valuation.get('methods', {}).get('market_comparables', {})
    pe = market.get('assumptions', {}).get('peers') or market.get('peer_observations', {})
    enterprise = valuation.get('enterprise_comparables', {})
    ev = enterprise.get('peers', {})
    multiples = enterprise.get('methods', {})
    tickers = list(dict.fromkeys([*selection.get('selected', []), *pe, *ev]))
    if not tickers:
        reason = selection.get('blocker') or market.get('reason') or 'The saved packet has no peer observations.'
        return f'<p>{e(reason)}</p>'
    rows, notes, filing_refs = [], [], []
    for ticker in tickers:
        pe_peer = pe.get(ticker, {})
        enterprise_peer = ev.get(ticker, {})
        close = pe_peer.get('close') or enterprise_peer.get('close', {})
        eps = pe_peer.get('eps', {})
        basis = enterprise_peer.get('basis', {})
        refs = [eps, *(row for items in basis.get('sources', {}).values() for row in items)]
        accessions = set()
        for row in refs:
            if accession := row.get('accn'):
                sources[accession] = row.get('filing_url')
                accessions.add(accession)
        if accessions:
            filing_refs.append('<li>' + e(ticker) + ' · '
                               + ', '.join(link(sources[accn], accn) for accn in sorted(accessions)) + '</li>')
        rows.append((ticker, close.get('trading_date') or '—', eps.get('end') or basis.get('period_end') or '—',
                     amount(close.get('close')), amount(eps.get('val')), fmt(pe_peer.get('multiple')),
                     amount(enterprise_peer.get('enterprise_value')),
                     *(fmt(multiples.get(key, {}).get('peer_multiples', {}).get(ticker))
                       for key in ('ev_revenue', 'ev_ebitda'))))
        if blocker := enterprise.get('peer_blockers', {}).get(ticker):
            notes.append(f'{ticker} · {blocker}')
    for label, result in [('P/E indication', market), ('Enterprise-value comparables', enterprise),
                          ('EV / revenue range', multiples.get('ev_revenue', {})),
                          ('EV / EBITDA range', multiples.get('ev_ebitda', {}))]:
        if reason := result.get('blocker') or result.get('reason'):
            notes.append(f'{label} · {reason}')
    return (table('Reported inputs and calculated peer multiples', ('Peer', 'Close date', 'Fiscal end',
                  'Close', 'Diluted EPS', 'P/E', 'Enterprise value', 'EV / sales', 'EV / EBITDA'), rows)
            + ('<h3>Peer filings</h3><ul>' + ''.join(filing_refs) + '</ul>' if filing_refs else '')
            + (list_html(notes) if notes else ''))


def valuation_chart(summary, close):
    methods = [method for method in summary['methods'].values() if not method.get('blocker')]
    if not methods:
        return '<p class="muted">Valuation ranges unavailable.</p>'
    endpoints = [Decimal(row[bound]) for row in methods for bound in ('low', 'high')]
    if close is not None:
        endpoints.append(close)
    lower, upper = min(endpoints), max(endpoints)

    def position(value):
        return Decimal(50) if lower == upper else (Decimal(value) - lower) / (upper - lower) * 100

    lines = ['<figure><figcaption><strong>Valuation ranges</strong> · Analyst estimates in USD per share. '
             'Dots show low and high. The solid tick marks the central estimate.'
             + (f' The dashed tick marks the reference close of {e(amount(close))}.'
                if close is not None else '') + '</figcaption>']
    reference = f'<b style="left:{position(close):.4f}%"></b>' if close is not None else ''
    for method in methods:
        low, high, central = (position(method[key]) for key in ('low', 'high', 'central'))
        lines.append(f'<div class="method"><strong>{e(method["label"])}</strong>'
                     '<div class="range-values">'
                     f'<span>Low {e(amount(method["low"]))}</span>'
                     f'<span>Mid {e(amount(method["central"]))}</span>'
                     f'<span>High {e(amount(method["high"]))}</span></div>'
                     '<div class="range" aria-hidden="true">'
                     f'<span style="left:{low:.4f}%;width:{high-low:.4f}%"></span>'
                     f'<em class="end" style="left:{low:.4f}%"></em><em class="end" style="left:{high:.4f}%"></em>'
                     f'<i style="left:{central:.4f}%"></i>{reference}</div></div>')
    lines.append(f'<div class="valuation-axis muted"><span>{e(amount(lower))}</span><span>{e(amount(upper))}</span></div>')
    return (''.join(lines) + '<p class="figure-source">Source: saved valuation worksheet. Mid is the central '
            'model estimate. For two-point methods, the base case is both mid and high. '
            '<a href="#valuation-bases">See methodology and valuation dates.</a></p></figure>')


def sensitivity(grid):
    if not grid:
        return ''
    rates = sorted({Decimal(cell['wacc']) for cell in grid})
    growth_rates = sorted({Decimal(cell['terminal_growth']) for cell in grid})
    prices = {(Decimal(cell['wacc']), Decimal(cell['terminal_growth'])): cell.get('implied_price') for cell in grid}
    return table('Analyst Estimate · DCF sensitivity in USD per share',
                 ('WACC / terminal growth', *(percent(growth) for growth in growth_rates)),
                 [(percent(rate), *(amount(prices.get((rate, growth))) for growth in growth_rates)) for rate in rates])


def model_evidence_appendix(packet):
    claims = [claim for claim in packet.get('evidence', [])
              if claim.get('scope') == 'model' and claim['status'] == 'VERIFIED' and claim.get('calculation')]
    if not claims:
        return ''
    rows = [(claim['text'], claim['claim_type'], amount(claim['calculation']['value']), ', '.join(
                 source.get('source') or source['period_end'] for source in claim['evidence']
                 if source.get('source') or source.get('period_end')))
            for claim in claims]
    return table('Model evidence · USD per share', ('Result', 'Classification', 'Value', 'Basis'), rows)


def earnings_call_quotes(decision):
    quotes = decision.get('earnings_call_quotes', [])
    if not quotes:
        return ''
    excerpts = []
    for row in quotes:
        analysis = ''.join(f'<p class="call-interpretation"><strong>{label}</strong> {e(row[key])}</p>'
                           for key, label in (('interpretation', 'Analyst interpretation'),
                                              ('valuation_effect', 'Valuation effect')) if row.get(key))
        excerpts.append(f'<div class="call-excerpt"><figure class="call-quote"><blockquote>“{e(row["quote"])}”</blockquote>'
                        f'<figcaption class="muted">{e(row["speaker"])} · {e(row["call_date"])} · '
                        f'{link(row["source_url"], "Transcript")} · {e(row["locator"])}</figcaption></figure>'
                        f'{analysis}</div>')
    return '<h3>Earnings call excerpts</h3>' + ''.join(excerpts)


def verification_summary(packet, decision, is_draft):
    review = packet['analyst_guardrails']['publication_review']
    dispositions = decision['dispositions']
    counts = Counter(entry['status'] for entry in dispositions.values())
    labels = {'open': 'Open', 'accepted_with_rationale': 'Accepted with rationale', 'resolved': 'Resolved'}
    status = ' · '.join(f'{counts[key]} {label.lower()}' for key, label in labels.items() if counts[key])
    status = status or 'No analyst review findings'
    automated = review.get('automated_status', 'unavailable').replace('_', ' ')
    rows = []
    for item in review.get('review_queue', {}).get('items', []):
        entry = dispositions.get(item['id'])
        if entry and (is_draft or entry['status'] == 'accepted_with_rationale'):
            rows.append((item['message'], labels[entry['status']], entry['rationale'] or 'Pending analyst review'))
    return ('<div class="verification"><h3>Analyst Guardrails</h3>'
            f'<p>Automated checks: {e(automated)} · {e(status)}</p>'
            + ('<div class="findings-table">' +
               table('Findings for the reader', ('Finding', 'Disposition', 'Analyst response'), rows) + '</div>'
               if rows else '')
            + '</div>')


def analyst_certification(decision, is_draft):
    if is_draft:
        return ('<div class="certification"><h2>Human analyst certification</h2>'
                '<p class="muted">Pending analyst review and approval.</p></div>')
    return ('<div class="certification"><h2>Human analyst certification</h2>'
            f'<p>{CERTIFICATION}</p><p><strong>{e(decision["analyst_name"])}</strong> · '
            f'{e(decision["analyst_email"])}<br>Certified {e(decision["approved_on"])} · '
            f'Report produced {e(decision["produced_on"])}</p></div>')


def render(packet, decision, approval_digest=None, *, draft_blockers=None):
    is_draft = draft_blockers is not None
    company = packet['company_profile']
    name = company.get('name') or company['ticker']
    close = packet['market_data'].get('dated_close') or {}
    close_value = Decimal(str(close['close'])) if close.get('close') is not None else None
    close_date = close.get('trading_date') or close.get('date') or 'Unavailable'
    target = Decimal(decision['target_price_usd']) if decision['target_price_usd'] else None
    upside = (target - close_value) / close_value if target is not None and close_value else None
    summary = packet['valuation'].get('summary') or {}
    valuation = packet['valuation']
    financials = packet['historical_financials']
    market_records = packet['market_data'].get('dashboard_metrics', {})
    financial_table, sources = key_financial_data(financials, market_records)
    selection = packet.get('analyst_guardrails', {}).get('publication_review', {}).get('peer_selection', {})
    stock_history = packet['market_data'].get('stock_history')
    exchange = dashboard_value(market_records.get('exchange', {}))
    profile = selection.get('subject', {})
    overview = ' · '.join(str(value) for value in (profile.get('sector'), profile.get('industry')) if value)
    statements = statement_appendix(packet['historical_financials'], valuation,
                                   packet['forecasts'].get('operating_forecast'), sources, is_draft=is_draft)
    statements += linked_statement_appendix(packet['forecasts'].get('linked_statements', {}), sources)
    peers = peer_appendix(selection, valuation, sources)
    metrics = [
        ('Analyst rating', decision['rating'] or 'Pending'), ('Analyst target', amount(target)),
        ('Reference close', amount(close_value)), ('Implied price change', percent(upside)),
        ('Target horizon', f'{decision["horizon_months"]} months' if decision['horizon_months'] else 'Pending'),
    ]
    approval = 'Draft preview · Internal analyst review' if is_draft else f'Approved {decision["approved_on"]}'
    overview_text = decision['company_overview'] or 'Company profile pending analyst review.'
    theses = decision['investment_thesis']
    risks = decision['risks']
    investment_analysis = decision.get('investment_analysis', '').strip()
    risk_analysis = decision.get('risk_analysis', '').strip()
    thesis_highlights = [
        excerpt(f'{row["title"]}: {row["statement"]}' if isinstance(row, dict) else row,
                min(210, (390 if investment_analysis else 500) // len(theses)))
        for row in theses]
    key_risks = [excerpt(row, min(160, (300 if risk_analysis else 400) // len(risks))) for row in risks]
    weighted_value = summary.get('weighted_indication')
    valuation_text = (f'Weighted model indication {e(amount(weighted_value))} per share.'
                      if weighted_value is not None else 'Weighted model indication unavailable.')
    dashboard = (
        '<section class="dashboard"><header>Equity Research Desk · Initiation of coverage</header>'
        f'<p class="muted">{e(company["ticker"])} · {e(exchange if exchange != "Unavailable" else "Exchange unavailable")} · {e(approval)} · USD</p>'
        + ('<div class="draft"><strong>Draft preview · Approval pending</strong></div>' if is_draft else '')
        + f'<h1>{e(name)}</h1>'
        + (f'<p class="muted">{e(overview)}</p>' if overview else '')
        + '<div class="byline">'
        + f'<strong>{e(decision.get("analyst_name") or "Analyst name pending")}</strong>'
        + (f'<span>{e(decision["analyst_email"])}</span>' if decision.get('analyst_email') else '')
        + f'<span>Report produced {e(decision.get("produced_on") or "pending")}</span></div>'
        + '<div class="metrics">'
        + ''.join(f'<div class="metric">{e(label)}<strong>{e(value)}</strong></div>' for label, value in metrics)
        + f'</div><p class="muted">Research date {e(company["as_of"][:10])} · Market close {e(close_date)}</p>'
        + '<div class="editorial-columns"><div class="cover-narrative">'
        + f'<h3>Company overview</h3><p>{e(excerpt(overview_text, 350))}</p>'
        + '<h3>Investment overview</h3>'
        + (list_html(thesis_highlights) if thesis_highlights else '<p class="muted">Pending analyst review.</p>')
        + (f'<p>{e(excerpt(investment_analysis, 230))}</p>' if investment_analysis else '')
        + '<h3>Key risks</h3>'
        + (list_html(key_risks) if key_risks else '<p class="muted">Pending analyst review.</p>')
        + (f'<p>{e(excerpt(risk_analysis, 215))}</p>' if risk_analysis else '')
        + '</div><div class="cover-data">'
        + performance(stock_history, company['ticker'])
        + financial_table
        + '<p class="figure-source">Reported Fact · Statement rows'
        + (f' · Fiscal year ended {e(end)}' if (end := financials.get('current_period', {}).get('end')) else '')
        + '. <a href="#filing-sources">Filing accessions</a> · '
          '<a href="#dashboard-sources">Market metrics and dates</a></p></div></div></section>'
    )
    products = (decision.get('industry_description') or profile.get('longBusinessSummary')
                or 'Business profile evidence is unavailable.')
    market_snapshot = ('<h3>Market snapshot</h3><dl class="market-strip">'
                       + ''.join(f'<div><dt>{e(label)}</dt><dd>{e(dashboard_value(market_records.get(key, {})))}</dd></div>'
                                 for key, label in LABELS.items() if key != 'exchange')
                       + '</dl>' + (f'<p>{e(decision["market_analysis"])}</p>' if decision.get('market_analysis') else
                                    '<p>Market cap describes size. Forward earnings and book multiples benchmark valuation. '
                                    'Net debt to equity measures balance-sheet leverage.</p>')
                       + '<p class="figure-source">'
                         '<a href="#dashboard-sources">Sources, dates, and availability</a></p>')
    method_rows = [(method['label'], f'{method["weight_pct"]}%' if method.get('weight_pct') is not None else 'Pending',
                    method.get('basis_date') or '—',
                    amount(method.get('central')), method.get('rationale') or method.get('blocker') or '—')
                   for method in summary.get('methods', {}).values()
                   if not method.get('blocker') or method.get('weight_pct')]
    withheld_methods = [method['label'] for method in summary.get('methods', {}).values()
                        if method.get('blocker') and not method.get('weight_pct')]
    reverse = valuation.get('reverse_dcf') or {}
    base = ((packet['assumptions'].get('operating_model') or {}).get('scenarios') or {}).get('base', {})
    reverse_comparison = (table('Reverse DCF · operating margin comparison',
                                ('Market close date', 'Market-implied', 'Analyst base case'),
                                [(reverse['close_date'], percent(reverse['implied_operating_margin']),
                                  percent(base.get('operating_margin')))])
                          if 'implied_operating_margin' in reverse else
                          f'<p class="muted">{e(reverse.get("blocker") or "Reverse DCF unavailable.")}</p>')
    valuation_section = (
        f'<p>{valuation_text}</p>'
        + (valuation_chart(summary, close_value) if summary.get('methods') else '')
        + ('<div id="valuation-bases" class="methodology-table">' +
           table('Analyst methodology selection', ('Method', 'Weight', 'Basis date', 'Central value', 'Rationale'),
                 method_rows) + '</div>' if method_rows else '')
        + (f'<p class="muted">Unavailable methods: {e(", ".join(withheld_methods))}.</p>' if withheld_methods else '')
        + reverse_comparison
        + (f'<p class="figure-source">Market context · Market cap {e(dashboard_value(market_records.get("market_cap", {})))} '
           f'· Forward P/E {e(dashboard_value(market_records.get("forward_pe", {})))} '
           f'· P/Book {e(dashboard_value(market_records.get("price_book", {})))} '
           f'· Net debt / equity {e(dashboard_value(market_records.get("net_debt_equity", {})))}. '
           '<a href="#dashboard-sources">Metric sources and bases</a>.</p>'
           if any(key in market_records for key in ('forward_pe', 'price_book', 'net_debt_equity')) else '')
        + f'<h3>Target rationale · Analyst judgment</h3><p>{e(decision["valuation_rationale"])}</p>'
    )
    tracking = thesis_tracking(decision, packet)
    review_section = verification_summary(packet, decision, is_draft)
    if draft_blockers:
        review_section += '<h3>Publication blockers</h3>' + list_html(draft_blockers)
    source_links = ''.join(f'<li>{link(url, accession)}</li>' for accession, url in sorted(sources.items()))
    appendix = (f'<h3 id="filing-sources">SEC filing accessions</h3><ul>{source_links}</ul><h3>Market reference</h3>'
                f'<p>{e(close_date)} · {link(close.get("source_url"), close.get("source") or "Saved market receipt")}</p>'
                + dashboard_sources(market_records)
                + model_evidence_appendix(packet)
                + f'<p class="source">Research packet SHA-256 {e(decision["packet_sha256"])}</p>')
    if not is_draft:
        appendix += f'<p class="source">Analyst approval SHA-256 {e(approval_digest)}</p>'
    appendix += analyst_certification(decision, is_draft)
    title = 'Draft preview' if is_draft else 'Initiation of coverage'
    preview_csp = ('<meta http-equiv="Content-Security-Policy" '
                   'content="default-src \'none\'; style-src \'unsafe-inline\'; base-uri \'none\'; form-action \'none\'">'
                   if is_draft else '')
    return (
        '<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        + preview_csp
        + f'<title>{e(company["ticker"])} · {title}</title><style>{STYLE}</style></head><body>'
        + dashboard
        + page('Industry and competitive positioning',
               f'<h3>Products and services</h3><p>{e(excerpt(products, 550))}</p>'
               + market_snapshot + industry_coverage(selection, decision.get('peer_commentary', {})))
        + page('Operating forecast', earnings_call_quotes(decision)
               + f'<h3>Forecast assumptions</h3><p>{e(decision["assumptions_rationale"])}</p>' + forecast(packet))
        + (page('Catalysts and analyst review', tracking) if tracking else '')
        + page('Analyst Guardrails and findings', review_section)
        + page('Valuation', valuation_section)
        + page('Financial statement and model appendix',
               statements + sensitivity(valuation.get('wacc_terminal_growth_sensitivity')))
        + page('Sources and comparables' if is_draft else 'Sources, comparables, and approval',
               '<h3>Comparable-company appendix</h3>' + peers + appendix)
        + '</body></html>\n'
    )
