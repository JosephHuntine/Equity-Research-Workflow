"""Collect and reconcile a dated stock-price series for the research packet."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation


HISTORY_FILE = 'stock_history.json'
LOOKBACK_DAYS = 364
CLOSE_TOLERANCE_USD = Decimal('.01')
BENCHMARK_SYMBOL = '^GSPC'


def market_daily_closes(ticker, start, end):
    raise ValueError('Configure an entitled WRDS source for daily stock and benchmark history.')


def valid_price(value):
    price = Decimal(str(value))
    if not price.is_finite() or price <= 0:
        raise ValueError('A market price is missing, nonfinite, or nonpositive.')
    return price


def range_coverage(prices, start, end, calendar_name):
    import pandas_market_calendars as calendars

    schedule = calendars.get_calendar(calendar_name).valid_days(start_date=start, end_date=end)
    expected = {session.date() for session in schedule}
    if not expected or prices.keys() != expected:
        return 'The daily history does not cover every regular session in the 52-week window.'
    if any('low' not in bar for bar in prices.values()):
        return 'A valid intraday high and low are required for every session in the window.'
    return None


def benchmark_history(reader, days, provider, source_url):
    source = {'ticker': BENCHMARK_SYMBOL, 'name': 'S&P 500', 'provider': provider,
              'source_url': source_url}
    start, end = min(days), max(days)
    try:
        metadata, observations = reader(BENCHMARK_SYMBOL, start, end)
        if (metadata.get('symbol') != BENCHMARK_SYMBOL or metadata.get('instrumentType') != 'INDEX'
                or metadata.get('currency') != 'USD' or metadata.get('exchangeTimezoneName') != 'America/New_York'):
            return {**source, 'blocker': 'The provider did not identify the expected USD S&P 500 index.'}
        matched = {}
        for day, raw_close, *_ in observations:
            if day in days:
                if day in matched:
                    return {**source, 'blocker': 'The benchmark returned duplicate closes for a trading date.'}
                matched[day] = str(valid_price(raw_close))
        if start not in matched or end not in matched:
            return {**source, 'blocker': 'The benchmark is missing a close at a stock chart endpoint.'}
    except Exception as error:
        return {**source, 'blocker': f'Benchmark closes are unavailable ({type(error).__name__}).'}
    return {**source, 'prices': [{'date': day.isoformat(), 'close': matched[day]} for day in sorted(matched)]}


def collect(ticker, receipt, *, reader=None, stock_provider='Daily market data',
            benchmark_provider='Daily index data', source_url=None):
    symbol = ticker.replace('.', '-')
    data = {
        'ticker': ticker, 'provider': stock_provider, 'source_url': source_url,
        'basis': 'Daily Close · split adjusted · excludes dividends',
    }
    if not receipt:
        return {**data, 'blocker': 'Stock performance requires a dated reference close.'}
    try:
        end = date.fromisoformat(receipt.get('trading_date') or receipt.get('date'))
        reference = valid_price(receipt['close'])
    except (InvalidOperation, KeyError, TypeError, ValueError):
        return {**data, 'blocker': 'The saved reference close has an invalid date or price.'}
    start = end - timedelta(days=LOOKBACK_DAYS)
    data.update({'requested_start': start.isoformat(), 'requested_end': end.isoformat()})
    read = reader or market_daily_closes
    try:
        metadata, observations = read(symbol, start, end)
    except Exception:
        return {**data, 'blocker': 'Daily closes are unavailable from the configured market data source.'}
    if (not isinstance(metadata, dict) or metadata.get('symbol') != symbol or metadata.get('currency') != 'USD'
            or metadata.get('exchangeTimezoneName') != 'America/New_York'
            or metadata.get('instrumentType') != 'EQUITY'):
        return {**data, 'blocker': 'The history provider did not identify the expected U.S. equity and USD price series.'}
    prices = {}
    try:
        for day, raw_price, *bounds in observations:
            if not start <= day <= end:
                continue
            if day in prices:
                return {**data, 'blocker': 'The history provider returned duplicate closes for a trading date.'}
            close = valid_price(raw_price)
            bar = {'date': day.isoformat(), 'close': str(close)}
            if len(bounds) == 2:
                try:
                    low, high = map(valid_price, bounds)
                    if low <= close <= high:
                        bar.update(low=str(low), high=str(high))
                except (InvalidOperation, ValueError):
                    pass
            prices[day] = bar
    except (InvalidOperation, TypeError, ValueError):
        return {**data, 'blocker': 'The daily series contains an invalid date or closing price.'}
    if len(prices) < 2 or end not in prices:
        return {**data, 'blocker': 'At least two daily closes including the reference session are required.'}
    series_close = Decimal(prices[end]['close'])
    difference = abs(series_close - reference)
    data['reference_reconciliation'] = {
        'date': end.isoformat(), 'reference_close': str(reference), 'series_close': str(series_close),
        'difference_usd': str(difference), 'tolerance_usd': str(CLOSE_TOLERANCE_USD),
    }
    if difference > CLOSE_TOLERANCE_USD:
        return {**data, 'blocker': 'The history close and saved reference close disagree on the reference session.'}
    calendar = receipt.get('calendar', 'NYSE')
    try:
        blocker = range_coverage(prices, start, end, calendar)
    except (ImportError, KeyError, ValueError):
        blocker = 'The U.S. regular-session calendar could not be checked.'
    return {**data, 'currency': 'USD', 'retrieved_on': datetime.now(timezone.utc).date().isoformat(),
            'exchange': metadata.get('fullExchangeName') or metadata.get('exchangeName'),
            'prices': [prices[day] for day in sorted(prices)],
            'benchmark': benchmark_history(read, prices, benchmark_provider, source_url),
            'range_coverage': {'calendar': calendar, 'session_count': len(prices), 'blocker': blocker}}
