"""Deterministic annual operating forecast and unlevered DCF."""
from dataclasses import dataclass, fields, replace
from datetime import date
from decimal import Decimal, InvalidOperation, localcontext

from .valuation import annual_fact, evidence


SCENARIOS = ('bear', 'base', 'bull')
ONE = Decimal(1)
ZERO = Decimal(0)


@dataclass(frozen=True)
class Drivers:
    revenue_growth: Decimal
    operating_margin: Decimal
    cash_tax_rate: Decimal
    depreciation_and_amortization_to_sales: Decimal
    capex_to_sales: Decimal
    operating_nwc_to_sales: Decimal
    wacc: Decimal
    terminal_growth: Decimal


@dataclass(frozen=True)
class FinancingYear:
    interest_rate: Decimal
    borrowings: Decimal
    repayments: Decimal
    dividends: Decimal


@dataclass(frozen=True)
class Assumptions:
    years: int
    opening_operating_nwc: Decimal
    debt: Decimal
    cash: Decimal
    diluted_shares: Decimal
    scenarios: dict[str, Drivers]
    financing: tuple[FinancingYear, ...] | None = None


def number(value, label):
    try:
        decimal = Decimal(str(value))
        if decimal.is_finite() and abs(decimal) <= Decimal('1e18'):
            return decimal
    except (InvalidOperation, ValueError):
        pass
    raise ValueError(f'{label} must be a finite number between -1e18 and 1e18.')


def parse_assumptions(data):
    """Require every driver explicitly so saved scenarios can be reproduced."""
    names = {field.name for field in fields(Assumptions)} - {'financing'}
    if not isinstance(data, dict) or not names <= data.keys() <= names | {'financing'}:
        raise ValueError('Forecast assumptions require ' + ', '.join(sorted(names)) + ', with optional financing.')
    years = data['years']
    if type(years) is not int or not 2 <= years <= 10:
        raise ValueError('Forecast years must be an integer from 2 to 10.')
    values = {field: number(data[field], field) for field in names - {'years', 'scenarios'}}
    if min(values['cash'], values['debt']) < 0 or values['diluted_shares'] <= 0:
        raise ValueError('Cash and debt must be nonnegative and diluted shares must be positive.')
    if not isinstance(data['scenarios'], dict) or data['scenarios'].keys() != set(SCENARIOS):
        raise ValueError('Supply exactly bear, base, and bull forecast scenarios.')
    scenarios = {}
    driver_names = [field.name for field in fields(Drivers)]
    for scenario in SCENARIOS:
        raw = data['scenarios'][scenario]
        if not isinstance(raw, dict) or raw.keys() != set(driver_names):
            raise ValueError(f'{scenario} must contain exactly: ' + ', '.join(driver_names))
        driver = Drivers(**{key: number(raw[key], f'{scenario}.{key}') for key in driver_names})
        if not (-ONE < driver.revenue_growth <= Decimal(5)
                and -ONE <= driver.operating_margin <= ONE
                and ZERO <= driver.cash_tax_rate <= ONE
                and ZERO <= driver.depreciation_and_amortization_to_sales <= ONE
                and ZERO <= driver.capex_to_sales <= ONE
                and -ONE <= driver.operating_nwc_to_sales <= ONE
                and ZERO < driver.wacc < ONE
                and -ONE < driver.terminal_growth < driver.wacc):
            raise ValueError(f'Invalid rates in {scenario}. Use decimal ratios and WACC above terminal growth.')
        scenarios[scenario] = driver
    financing = None
    if 'financing' in data:
        schedule = data['financing']
        if not isinstance(schedule, list) or len(schedule) != years:
            raise ValueError('Provide exactly one financing entry per forecast year.')
        financing = []
        keys = {field.name for field in fields(FinancingYear)}
        for index, row in enumerate(schedule, 1):
            if not isinstance(row, dict) or row.keys() != keys:
                raise ValueError(f'Financing year {index} requires interest_rate, borrowings, repayments, and dividends.')
            amounts = {key: number(row[key], f'Financing year {index} {key}') for key in keys}
            if min(amounts.values()) < ZERO or amounts['interest_rate'] > ONE:
                raise ValueError(f'Financing year {index} requires nonnegative amounts and an interest rate from 0 to 1.')
            financing.append(FinancingYear(**amounts))
        financing = tuple(financing)
    return Assumptions(years=years, scenarios=scenarios, financing=financing, **values)


def operating_year(prior_revenue, prior_nwc, growth, drivers):
    revenue = prior_revenue * (ONE + growth)
    ebit = revenue * drivers.operating_margin
    cash_taxes = max(ebit, ZERO) * drivers.cash_tax_rate
    depreciation = revenue * drivers.depreciation_and_amortization_to_sales
    capex = revenue * drivers.capex_to_sales
    nwc = revenue * drivers.operating_nwc_to_sales
    change = nwc - prior_nwc
    return {
        'revenue': revenue, 'operating_income': ebit, 'cash_taxes': cash_taxes,
        'nopat': ebit - cash_taxes, 'depreciation_and_amortization': depreciation,
        'capex': capex, 'operating_nwc': nwc, 'change_in_operating_nwc': change,
        'unlevered_free_cash_flow': ebit - cash_taxes + depreciation - capex - change,
    }


def dcf(opening_revenue, assumptions, drivers):
    if not ZERO < drivers.wacc < ONE or not -ONE < drivers.terminal_growth < drivers.wacc:
        raise ValueError('WACC must be positive and above terminal growth.')
    nwc = assumptions.opening_operating_nwc
    revenue = opening_revenue
    projection = []
    for year in range(1, assumptions.years + 1):
        row = operating_year(revenue, nwc, drivers.revenue_growth, drivers)
        row['year'] = year
        row['discounted_ufcf'] = row['unlevered_free_cash_flow'] / (ONE + drivers.wacc) ** year
        projection.append(row)
        revenue, nwc = row['revenue'], row['operating_nwc']
    # Recalculate terminal working-capital investment at the steady-state growth rate.
    terminal = operating_year(revenue, nwc, drivers.terminal_growth, drivers)
    terminal_ufcf = terminal['unlevered_free_cash_flow']
    terminal_value = terminal_ufcf / (drivers.wacc - drivers.terminal_growth)
    terminal_pv = terminal_value / (ONE + drivers.wacc) ** assumptions.years
    forecast_pv = sum(row['discounted_ufcf'] for row in projection)
    enterprise = forecast_pv + terminal_pv
    net_debt = assumptions.debt - assumptions.cash
    equity = enterprise - net_debt
    return projection, {
        'terminal_year': terminal, 'terminal_value': terminal_value,
        'discounted_terminal_value': terminal_pv, 'discounted_forecast_ufcf': forecast_pv,
        'enterprise_value': enterprise, 'debt': assumptions.debt, 'cash': assumptions.cash,
        'net_debt': net_debt, 'equity_value': equity, 'diluted_shares': assumptions.diluted_shares,
        'implied_price': equity / assumptions.diluted_shares,
    }


def viable_valuation(value):
    if value['terminal_year']['unlevered_free_cash_flow'] <= 0:
        return 'The terminal year has nonpositive unlevered free cash flow.'
    if value['equity_value'] <= 0:
        return 'The enterprise-to-equity bridge yields nonpositive equity value.'
    return None


def reverse_dcf(revenue, assumptions, base, close, anchor):
    if not close:
        return {'blocker': 'A dated market close is required for reverse DCF.'}
    close_date = close.get('trading_date') or close.get('date')
    if not close_date or not anchor.get('filed'):
        return {'blocker': 'Reverse DCF needs both a market close date and a filing date for the annual base.'}
    try:
        if date.fromisoformat(close_date) <= date.fromisoformat(anchor['filed']):
            return {'blocker': 'The market close must follow the filing date of the annual revenue base.'}
        observed = number(close.get('close'), 'market close')
    except ValueError as error:
        return {'blocker': str(error)}
    if observed <= 0:
        return {'blocker': 'A positive dated market close is required for reverse DCF.'}

    lower, upper = ZERO, ONE
    low = dcf(revenue, assumptions, replace(base, operating_margin=lower))[1]['implied_price']
    high = dcf(revenue, assumptions, replace(base, operating_margin=upper))[1]['implied_price']
    if not low <= observed <= high or low == high:
        return {'blocker': 'The market close cannot be matched by an operating margin between 0% and 100%.'}

    for _ in range(64):
        midpoint = (lower + upper) / 2
        trial = dcf(revenue, assumptions, replace(base, operating_margin=midpoint))[1]
        if trial['implied_price'] < observed:
            lower = midpoint
        else:
            upper = midpoint
    margin = (lower + upper) / 2
    solved = dcf(revenue, assumptions, replace(base, operating_margin=margin))[1]
    if blocker := viable_valuation(solved):
        return {'blocker': blocker}
    return {'market_close': observed, 'close_date': close_date,
            'base_operating_margin': base.operating_margin, 'implied_operating_margin': margin,
            'margin_difference': margin - base.operating_margin, 'implied_price': solved['implied_price'],
            'method': 'Solve for constant EBIT margin with other base assumptions fixed.'}


def sensitivity(revenue, assumptions, base):
    step = Decimal('.01')
    grid = []
    for wacc in (base.wacc - step, base.wacc, base.wacc + step):
        for growth in (base.terminal_growth - step, base.terminal_growth, base.terminal_growth + step):
            cell = {'wacc': wacc, 'terminal_growth': growth}
            try:
                value = dcf(revenue, assumptions, replace(base, wacc=wacc, terminal_growth=growth))[1]
                blocker = viable_valuation(value)
                cell.update({'blocker': blocker} if blocker else {'implied_price': value['implied_price']})
            except ValueError as error:
                cell['blocker'] = str(error)
            grid.append(cell)
    return grid


def json_values(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {key: json_values(item) for key, item in value.items()}
    if isinstance(value, list):
        return [json_values(item) for item in value]
    return value


def compute(facts, config, close, *, raw=None):
    """Use matched annual revenue and a frozen analyst assumptions document."""
    if facts.get('mode', 'annual') != 'annual':
        return {'blocker': 'An annual revenue base is required for the operating forecast.'}
    if config is None:
        return {'blocker': 'Supply an analyst forecast assumptions file to run the operating forecast and DCF.'}
    anchor = annual_fact(facts, 'revenue', 'current', 'USD')
    if anchor is None or number(anchor['val'], 'annual revenue') <= 0:
        return {'blocker': 'A positive SEC-reported annual revenue base is required.'}

    with localcontext() as context:
        context.prec = 34
        assumptions = parse_assumptions(config)
        revenue = number(anchor['val'], 'annual revenue')
        scenarios = {}
        for name, drivers in assumptions.scenarios.items():
            rows, value = dcf(revenue, assumptions, drivers)
            blocker = viable_valuation(value)
            scenarios[name] = {'forecast': rows, 'dcf': {'blocker': blocker} if blocker else value}

        base = assumptions.scenarios['base']
        from .linked_statements import build as build_linked_statements
        return json_values({
            'currency': 'USD',
            'valuation_date': anchor['end'],
            'calculation_trace': {
                'unlevered_free_cash_flow': 'EBIT - cash taxes + D&A - capex - change in operating NWC',
                'terminal_value': 'Next-year UFCF / (WACC - terminal growth)',
                'enterprise_value': 'Sum of discounted forecast UFCF and discounted terminal value',
                'equity_value': 'Enterprise value - debt + cash',
                'implied_price': 'Equity value / diluted shares',
            },
            'annual_revenue': {'value': revenue, 'source': evidence(anchor)},
            'assumptions': config,
            'scenario_order': list(SCENARIOS),
            'scenarios': scenarios,
            'linked_statements': build_linked_statements(facts, raw, anchor, assumptions, scenarios),
            'wacc_terminal_growth_sensitivity': sensitivity(revenue, assumptions, base),
            'reverse_dcf': reverse_dcf(revenue, assumptions, base, close, anchor),
            'limitations': [
                'DCF uses the historical fiscal year end as its valuation date and year-end discounting.',
                'Reverse DCF compares that fiscal-year-end model with the dated close. No stub-period adjustment is applied.',
                'Cash taxes floor taxable EBIT at zero. Tax-loss carryforwards are excluded.',
                'Net debt uses analyst-entered debt and cash. Other equity bridge adjustments require separate review.',
                'DCF is a scenario estimate with pending analyst approval.',
            ],
        })


def render(model):
    lines = ['### Operating forecast and discounted cash flow', '']
    if blocker := model.get('blocker'):
        return [*lines, blocker]
    if basis := model.get('assumption_basis'):
        lines += [basis + '.', '']
    lines += [
        f"Analyst estimates using SEC-reported annual revenue and a {model['valuation_date']} valuation date.",
        '',
        '| Scenario | Year-one revenue (USD) | Year-one UFCF (USD) | DCF implied price (USD/share) |',
        '|---|---:|---:|---:|',
    ]
    for name in model['scenario_order']:
        row = model['scenarios'][name]
        first, value = row['forecast'][0], row['dcf']
        implied = (f"{Decimal(value['implied_price']):,.2f}" if 'implied_price' in value
                   else value['blocker'])
        lines.append(f"| {name.title()} | {Decimal(first['revenue']):,.0f} | "
                     f"{Decimal(first['unlevered_free_cash_flow']):,.0f} | {implied} |")
    reverse = model['reverse_dcf']
    if blocker := reverse.get('blocker'):
        lines += ['', f'Reverse DCF unavailable. {blocker}']
    else:
        implied = Decimal(reverse['implied_operating_margin'])
        base = Decimal(reverse['base_operating_margin'])
        lines += ['', f"At the {reverse['close_date']} market close, the implied steady operating "
                  f"margin is {implied:.1%} compared with the base assumption of {base:.1%}."]
    linked = model.get('linked_statements', {})
    if reason := linked.get('blocker'):
        lines += ['', 'Linked statements unavailable. ' + reason]
    elif linked:
        opening = linked['opening_balance']
        lines += ['', '### Linked statement and debt schedule', '',
                  f"Opening balance as of {opening['period_end']}, SEC accession {opening['accession']}.", '',
                  '| Scenario | Year | Net income (USD) | Operating cash flow (USD) | Ending cash (USD) | Ending debt (USD) | Book equity (USD) |',
                  '|---|---:|---:|---:|---:|---:|---:|']
        notes = []
        for name, projection in linked['scenarios'].items():
            for row in projection['rows']:
                values = (row['income_statement']['net_income'], row['cash_flow']['operating_cash_flow'],
                          *(row['balance_sheet'][field] for field in ('cash', 'debt', 'equity')))
                lines.append(f"| {name.title()} | {row['year']} | " + ' | '.join(
                    f'{Decimal(value):,.0f}' for value in values) + ' |')
            if reason := projection.get('blocker'):
                notes.append(f"- {name.title()} year {projection['blocked_year']}: {reason}")
        lines += ['', *notes]
    return [*lines, '', *model['limitations']]
