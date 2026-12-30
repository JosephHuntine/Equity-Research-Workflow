"""Collect dated Compustat market observations and I/B/E/S estimates via WRDS."""
from contextlib import closing
from datetime import timedelta

from closing_price import last_session, market_sessions
from . import market_history
from .operating_model import json_values


PRICE_SOURCE = 'WRDS · Compustat Security Daily'
INDEX_SOURCE = 'WRDS · Compustat Index Daily'
SOURCE_URL = 'https://wrds-www.wharton.upenn.edu/pages/about/data-vendors/sp-global-market-intelligence/'
ESTIMATES_URL = 'https://wrds-www.wharton.upenn.edu/pages/about/data-vendors/vendor-partner-ibes/'
EXCHANGES = {11: 'NYSE', 14: 'Nasdaq'}


def collect(ticker, candidates, cutoff, calendar, username, password):
    from psycopg2 import connect

    sessions, effective = market_sessions(cutoff, calendar or 'NYSE')
    session = last_session(sessions, effective)
    end = session.trading_date
    start = end - timedelta(days=market_history.LOOKBACK_DAYS)
    symbols = list(dict.fromkeys(symbol.upper() for symbol in (ticker, *candidates)))
    with closing(connect(host='wrds-pgdata.wharton.upenn.edu', port=9737, dbname='wrds', user=username,
                 password=password, sslmode='require', connect_timeout=10,
                 options='-c statement_timeout=15000')) as database, database.cursor() as cursor:
        database.set_session(readonly=True)
        cursor.execute("""
            select distinct c.gind from comp.security s join comp.company c using (gvkey)
            where s.tic=%s and s.excntry='USA' and s.secstat='A' and s.tpci='0'
        """, (ticker,))
        industries = [row[0] for row in cursor.fetchall() if row[0]]
        industry = industries[0] if len(industries) == 1 else None
        if industry:
            cursor.execute("""
                select s.tic from comp.company c join comp.security s on (s.gvkey=c.gvkey and s.iid=c.priusa)
                join comp.secd d on (d.gvkey=s.gvkey and d.iid=s.iid and d.datadate=%s)
                where c.gind=%s and s.excntry='USA' and s.secstat='A' and s.tpci='0'
                    and s.tic is not null and d.prccd>0 and d.cshoc>0 and d.curcdd='USD'
                order by d.prccd*d.cshoc desc, s.tic limit 13
            """, (end, industry))
            cohort = [row[0] for row in cursor.fetchall() if row[0] != ticker]
        else:
            cohort = []
        cursor.execute("""
            select s.tic,s.gvkey,s.iid,s.cusip,s.exchg,c.gind,c.loc,c.busdesc,d.prccd,d.cshoc,d.ajexdi
            from comp.security s join comp.company c using (gvkey)
            join comp.secd d on (d.gvkey=s.gvkey and d.iid=s.iid and d.datadate=%s)
            where s.tic=any(%s) and s.excntry='USA' and s.tpci='0' and s.secstat='A'
                and d.curcdd='USD' and d.prccd>0
        """, (end, list(dict.fromkeys([*symbols, *cohort]))))
        listings = {}
        ambiguous = set()
        for row in cursor.fetchall():
            if row[0] in listings:
                ambiguous.add(row[0])
            listings[row[0]] = row
        for symbol in ambiguous:
            del listings[symbol]
        if ticker not in listings:
            raise ValueError('WRDS has no unique U.S. stock close for the expected session.')

        profiles, receipts = {}, {}
        for symbol, gvkey, iid, cusip, exchange, gind, country, description, price, shares, _ in listings.values():
            market_cap = price * shares if shares and shares > 0 else None
            profiles[symbol] = {'industryKey': gind, 'country': country, 'currency': 'USD',
                                'marketCap': float(market_cap) if market_cap is not None else None,
                                'longBusinessSummary': description or ''}
            receipts[symbol] = {'ticker': symbol, 'trading_date': end.isoformat(), 'close': str(price),
                                'currency': 'USD', 'source': PRICE_SOURCE, 'source_url': SOURCE_URL,
                                'price_field': 'Close', 'provider_price_field': 'PRCCD', 'adjusted': False,
                                'cutoff': effective.isoformat(), 'session_close': session.close_time.isoformat(),
                                'calendar': 'NASDAQ' if exchange == 14 else 'NYSE',
                                'shares_outstanding': shares, 'shares_field': 'CSHOC', 'gvkey': gvkey, 'iid': iid}

        _, gvkey, iid, cusip, exchange, _, _, _, _, _, end_factor = listings[ticker]
        cursor.execute("""
            select datadate,prccd,prcld,prchd,ajexdi from comp.secd
            where gvkey=%s and iid=%s and datadate between %s and %s and curcdd='USD' and prccd>0
            order by datadate
        """, (gvkey, iid, start, end))
        stock_rows = [(day, *(value * end_factor / factor if value and end_factor and factor and factor > 0
                              else None for value in (price, low, high)))
                      for day, price, low, high, factor in cursor.fetchall()]
        cursor.execute("""
            select d.datadate,d.prccd from comp.idx_daily d join comp.idx_index i using (gvkeyx)
            where i.gvkeyx='000003' and i.indexid='500' and d.datadate between %s and %s and d.prccd>0
            order by d.datadate
        """, (start, end))
        index_rows = cursor.fetchall()
        consensus = None
        if cusip:
            cursor.execute("""
                select statpers,fpedats,meanest,numest from ibes.statsum_epsus
                where cusip=%s and measure='EPS' and fpi='1' and curcode='USD' and estflag='P'
                    and statpers between %s and %s and fpedats>%s and meanest>0 and numest>0
                order by statpers desc limit 1
            """, (cusip[:8], end - timedelta(days=62), end, end))
            if row := cursor.fetchone():
                observed, period, mean, count = row
                consensus = {'observed_on': observed.isoformat(), 'period_end': period.isoformat(),
                             'value': str(mean), 'analysts': int(count), 'source': 'WRDS · I/B/E/S Summary',
                             'source_url': ESTIMATES_URL}

    def series(symbol, start_day, end_day):
        if symbol == market_history.BENCHMARK_SYMBOL:
            return {'symbol': symbol, 'currency': 'USD', 'instrumentType': 'INDEX',
                    'exchangeTimezoneName': 'America/New_York'}, index_rows
        return {'symbol': symbol, 'currency': 'USD', 'instrumentType': 'EQUITY',
                'exchangeTimezoneName': 'America/New_York', 'fullExchangeName': EXCHANGES.get(exchange)}, stock_rows

    history = market_history.collect(ticker, receipts[ticker], reader=series, stock_provider=PRICE_SOURCE,
                                     benchmark_provider=INDEX_SOURCE, source_url=SOURCE_URL)
    return json_values({'provider': PRICE_SOURCE, 'source_url': SOURCE_URL, 'receipts': receipts,
                        'profiles': profiles, 'cohorts': {industry: cohort} if industry else {},
                        'history': history, 'forward_eps': consensus})
