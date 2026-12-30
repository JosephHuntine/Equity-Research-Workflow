"""Reconcile saved cash, balance sheet, debt, and DCF bridges."""
from decimal import Decimal, localcontext


def decimals(row, *keys):
    return (Decimal(str(row[key])) for key in keys)


def matches(actual, expected):
    return abs(actual - expected) <= max(Decimal('0.000001'), abs(expected) * Decimal('1e-28'))


def failures(model):
    inputs = model['assumptions']
    opening_debt, opening_cash, opening_shares = decimals(inputs, 'debt', 'cash', 'diluted_shares')
    linked = model['linked_statements']
    with localcontext() as context:
        context.prec = 50
        for case, scenario in model['scenarios'].items():
            dcf = scenario['dcf']
            if not dcf.get('blocker'):
                enterprise, pv_forecast, pv_terminal, net_debt, equity, price = decimals(
                    dcf, 'enterprise_value', 'discounted_forecast_ufcf', 'discounted_terminal_value',
                    'net_debt', 'equity_value', 'implied_price')
                forecast_pv = sum(Decimal(row['discounted_ufcf']) for row in scenario['forecast'])
                debt, cash, shares = decimals(dcf, 'debt', 'cash', 'diluted_shares')
                if not all((matches(pv_forecast, forecast_pv), matches(enterprise, pv_forecast + pv_terminal),
                            (debt, cash, shares) == (opening_debt, opening_cash, opening_shares),
                            matches(net_debt, opening_debt - opening_cash), matches(equity, enterprise - net_debt),
                            matches(price, equity / opening_shares))):
                    yield {'case': case, 'check': 'dcf_equity_bridge'}

            projection = linked.get('scenarios', {}).get(case)
            if not projection:
                continue
            prior = linked['opening_balance']
            expected_rows = projection.get('blocked_year', len(scenario['forecast']) + 1) - 1
            if (len(projection['rows']) != expected_rows
                    or tuple(decimals(prior, 'cash', 'debt', 'operating_nwc'))
                    != (opening_cash, opening_debt, Decimal(inputs['opening_operating_nwc']))):
                yield {'case': case, 'check': 'linked_schedule_basis'}
            for row, operating, plan in zip(projection['rows'], scenario['forecast'], inputs['financing']):
                balance, debt, flow = (row[key] for key in ('balance_sheet', 'debt_schedule', 'cash_flow'))
                previous_cash, previous_debt, previous_equity, prior_productive = decimals(
                    prior, 'cash', 'debt', 'equity', 'productive_assets')
                assets, liabilities, equity, cash, ending_debt, productive_assets = decimals(
                    balance, 'assets', 'liabilities', 'equity', 'cash', 'debt', 'productive_assets')
                reported_open_cash, cfo, cfi, cff, reported_cash = decimals(
                    flow, 'beginning_cash', 'operating_cash_flow', 'investing_cash_flow', 'financing_cash_flow', 'ending_cash')
                borrowings, repayments, dividends, rate = decimals(
                    plan, 'borrowings', 'repayments', 'dividends', 'interest_rate')
                reported_open_debt, reported_end_debt, interest = decimals(debt, 'beginning_debt', 'ending_debt', 'interest')
                ebit, da, capex, change = decimals(
                    operating, 'operating_income', 'depreciation_and_amortization', 'capex', 'change_in_operating_nwc')
                levered_income, levered_taxes = decimals(row['income_statement'], 'net_income', 'taxes')
                cash_taxes, ufcf = decimals(operating, 'cash_taxes', 'unlevered_free_cash_flow')
                working_assets, payables, nwc, other_assets, other_liabilities = decimals(
                    balance, 'working_assets', 'payables', 'operating_nwc', 'other_assets', 'other_liabilities')
                checks = {
                    'debt_rollforward': all((
                        matches(reported_open_debt, previous_debt), matches(ending_debt, reported_end_debt),
                        matches(ending_debt, previous_debt + borrowings - repayments),
                        matches(interest, previous_debt * rate),
                    )),
                    'cash_rollforward': all((
                        matches(reported_open_cash, previous_cash), matches(cash, reported_cash),
                        matches(levered_income, ebit - interest - levered_taxes),
                        matches(cfo, levered_income + da - change), matches(cfi, -capex),
                        matches(cff, borrowings - repayments - dividends), matches(cash, previous_cash + cfo + cfi + cff),
                        matches(ufcf, cfo + cfi + interest + levered_taxes - cash_taxes),
                    )),
                    'balance_sheet': all((
                        matches(assets, cash + productive_assets + working_assets + other_assets),
                        matches(liabilities, ending_debt + payables + other_liabilities),
                        matches(assets, liabilities + equity), matches(equity, previous_equity + levered_income - dividends),
                        matches(productive_assets, prior_productive + capex - da),
                        matches(nwc, working_assets - payables), matches(nwc, Decimal(operating['operating_nwc'])),
                    )),
                }
                for check, passed in checks.items():
                    if not passed:
                        yield {'case': case, 'year': row['year'], 'check': check}
                prior = balance
