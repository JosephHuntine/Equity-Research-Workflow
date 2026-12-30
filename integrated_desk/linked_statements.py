"""Project a simplified balance sheet, debt schedule, and cash flow statement."""
from .annual_evidence import AnnualEvidence, reported_value, total
from .valuation import evidence


OPENING_TAGS = {
    'assets': ('Assets',),
    'liabilities': ('Liabilities',),
    'equity': ('StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest', 'StockholdersEquity'),
    'cash': ('CashAndCashEquivalentsAtCarryingValue',),
    'productive_assets': ('PropertyPlantAndEquipmentNet',),
    'receivables': ('AccountsReceivableNetCurrent', 'AccountsNotesAndOtherReceivablesNetCurrent', 'ReceivablesNetCurrent'),
    'inventory': ('InventoryNet',),
    'payables': ('AccountsPayableCurrent',),
}


def opening_balance(facts, raw, anchor, assumptions):
    if not raw:
        raise ValueError('Saved SEC company facts are required for the opening balance sheet.')
    annual = AnnualEvidence(raw, anchor['accn'], int(facts['cik']), anchor['start'], anchor['end'])
    facts_by_field = {key: annual.find(tags) for key, tags in OPENING_TAGS.items()}
    debt_rows = annual.debt_rows()
    values = {key: reported_value(row) for key, row in facts_by_field.items()}
    if any(value < 0 for key, value in values.items() if key != 'equity') or any(
            reported_value(row) < 0 for row in debt_rows):
        raise ValueError('Opening balance-sheet assets, liabilities, and debt must be nonnegative.')
    if intangibles := annual.find(('FiniteLivedIntangibleAssetsNet',), required=False):
        intangible_value = reported_value(intangibles)
        if intangible_value < 0:
            raise ValueError('Opening finite-lived intangibles must be nonnegative.')
        values['productive_assets'] += intangible_value

    working_assets = values['receivables'] + values['inventory']
    nwc = working_assets - values['payables']
    debt = total(debt_rows)
    if (values['cash'], debt, nwc) != (assumptions.cash, assumptions.debt, assumptions.opening_operating_nwc):
        raise ValueError('Opening SEC cash, debt, and operating working capital must match the DCF inputs.')
    if values['assets'] != values['liabilities'] + values['equity']:
        raise ValueError('Opening SEC assets do not equal liabilities plus equity for the selected accession.')
    other_assets = values['assets'] - values['cash'] - values['productive_assets'] - working_assets
    other_liabilities = values['liabilities'] - debt - values['payables']
    if min(other_assets, other_liabilities) < 0:
        raise ValueError('The opening SEC components exceed reported assets or liabilities.')

    sources = {key: [evidence(row)] for key, row in facts_by_field.items()}
    if intangibles:
        sources['productive_assets'].append(evidence(intangibles))
    sources['debt'] = [evidence(row) for row in debt_rows]
    return {
        'period_end': anchor['end'], 'accession': anchor['accn'], 'sources': sources,
        'cash': values['cash'], 'debt': debt, 'equity': values['equity'],
        'productive_assets': values['productive_assets'], 'operating_nwc': nwc,
        'working_assets': working_assets, 'payables': values['payables'],
        'other_assets': other_assets, 'other_liabilities': other_liabilities,
        'assets': values['assets'], 'liabilities': values['liabilities'],
    }


def project(start, financing, operations, drivers, revenue):
    balance = start
    payables_ratio = start['payables'] / revenue
    rows = []
    for row, assumptions in zip(operations, financing, strict=True):
        debt = balance['debt'] + assumptions.borrowings - assumptions.repayments
        interest = balance['debt'] * assumptions.interest_rate
        pretax = row['operating_income'] - interest
        taxes = max(pretax, 0) * drivers.cash_tax_rate
        net_income = pretax - taxes
        operating_cash = net_income + row['depreciation_and_amortization'] - row['change_in_operating_nwc']
        financing_cash = assumptions.borrowings - assumptions.repayments - assumptions.dividends
        cash = balance['cash'] + operating_cash - row['capex'] + financing_cash
        productive_assets = balance['productive_assets'] + row['capex'] - row['depreciation_and_amortization']
        payables = row['revenue'] * payables_ratio
        working_assets = row['operating_nwc'] + payables
        result = {'rows': rows, 'blocked_year': row['year']}
        if cash < 0:
            return {**result, 'blocker': 'The financing plan leaves a cash shortfall.', 'funding_gap': -cash}
        if min(debt, productive_assets, working_assets) < 0:
            return {**result, 'blocker': 'The plan produces negative debt, productive assets, or operating current assets.'}

        equity = balance['equity'] + net_income - assumptions.dividends
        assets = cash + productive_assets + working_assets + start['other_assets']
        liabilities = debt + payables + start['other_liabilities']
        next_balance = {
            'cash': cash, 'debt': debt, 'equity': equity, 'productive_assets': productive_assets,
            'working_assets': working_assets, 'payables': payables, 'operating_nwc': row['operating_nwc'],
            'other_assets': start['other_assets'], 'other_liabilities': start['other_liabilities'],
            'assets': assets, 'liabilities': liabilities,
        }
        rows.append({
            'year': row['year'], 'balance_sheet': next_balance,
            'income_statement': {'ebit': row['operating_income'], 'interest': interest, 'pretax_income': pretax,
                                 'taxes': taxes, 'net_income': net_income},
            'cash_flow': {'beginning_cash': balance['cash'], 'operating_cash_flow': operating_cash,
                          'investing_cash_flow': -row['capex'], 'financing_cash_flow': financing_cash,
                          'ending_cash': cash},
            'debt_schedule': {'beginning_debt': balance['debt'], 'borrowings': assumptions.borrowings,
                              'repayments': assumptions.repayments, 'dividends': assumptions.dividends,
                              'interest_rate': assumptions.interest_rate, 'interest': interest, 'ending_debt': debt},
        })
        balance = next_balance
    return {'rows': rows}


def build(facts, raw, anchor, assumptions, scenarios):
    if assumptions.financing is None:
        return {'blocker': 'Supply an explicit financing plan to project the linked statements.'}
    try:
        start = opening_balance(facts, raw, anchor, assumptions)
    except (ValueError, KeyError, TypeError) as error:
        return {'blocker': str(error)}
    revenue = reported_value(anchor)
    return {
        'opening_balance': start,
        'basis': [
            'Financing inputs apply to each scenario. Borrowings, repayments, and dividends occur at year end.',
            'Interest uses beginning debt. The expense uses the same effective rate as cash interest.',
            'Levered net income uses cash taxes on positive pretax income as a tax expense proxy.',
            'Payables follow the opening payables-to-sales ratio. Other asset and liability balances remain flat.',
            'Capex and D&A roll through net PP&E and tagged finite-lived intangibles. Equity moves with net income and dividends.',
            'The schedule projects no new financing beyond the explicit plan. The DCF uses unlevered cash flow and opening net debt.',
        ],
        'scenarios': {case: project(start, assumptions.financing, scenario['forecast'], assumptions.scenarios[case], revenue)
                      for case, scenario in scenarios.items()},
    }
