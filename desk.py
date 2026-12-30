"""Command-line entry point for Equity Research Desk."""
import argparse
import json
import math
from pathlib import Path
import sys
import time

from closing_price import parse_cutoff
from integrated_desk.operating_model import parse_assumptions
from integrated_desk.pipeline import DEFAULT_REPORTING_MODE, REPORTING_MODES, Desk, PartFailure, PROJECT, TICKER
from integrated_desk.valuation_summary import parse_policy
from integrated_desk.agents.model_api import GEMINI_SETTINGS, load_api_config, verify_gemini_access


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('ticker', nargs='?', type=str.upper, help='U.S.-listed ticker to research')
    parser.add_argument('--mode', choices=REPORTING_MODES, default=DEFAULT_REPORTING_MODE,
                        help='Reporting period (default: %(default)s)')
    parser.add_argument('--peers', nargs='+', default=[], help='Additional candidate peers, separated by spaces or commas')
    parser.add_argument('--peer-override', nargs=2, metavar=('FIRST', 'SECOND'), help='Use exactly two analyst-selected peers')
    parser.add_argument('--peer-rationale', help='Explain the analyst peer override')
    prices = parser.add_mutually_exclusive_group()
    prices.add_argument('--price', type=float, help='Scenario reference price in USD')
    prices.add_argument('--price-cutoff', help='Use the last regular close before this ISO timestamp with offset')
    parser.add_argument('--price-calendar', choices=('NYSE', 'NASDAQ'))
    parser.add_argument('--output', type=Path, default=PROJECT / 'runs')
    parser.add_argument('--forecast-assumptions', help='Analyst assumptions JSON path, or - to read JSON from stdin')
    parser.add_argument('--valuation-policy', type=Path, help='Analyst methodology weights and rationale JSON path')
    parser.add_argument('--reviewed-instructions', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--check-api', action='store_true', help='Check Gemini model access without running research')
    parser.add_argument('--env-file', type=Path, default=PROJECT / '.env')
    args = parser.parse_args(argv)

    if args.check_api:
        if args.ticker is not None:
            parser.error('--check-api does not take a ticker')
        try:
            config = load_api_config(args.env_file)
            verify_gemini_access(config['gemini_key'])
        except ValueError as error:
            print(f'API check failed: {error}', file=sys.stderr)
            return 1
        print(f'Gemini model access verified: {GEMINI_SETTINGS.model}')
        return 0

    if not args.ticker or not TICKER.fullmatch(args.ticker):
        parser.error('Enter a valid ticker symbol')
    peers = list(dict.fromkeys(symbol for item in args.peers for symbol in item.upper().replace(',', ' ').split()))
    if any(not TICKER.fullmatch(symbol) or symbol == args.ticker for symbol in peers):
        parser.error('Enter valid comparable symbols distinct from the subject')
    peer_override = None
    if args.peer_override is not None or args.peer_rationale is not None:
        from integrated_desk.peer_selection import parse_override
        if peers:
            parser.error('Choose either additional peer candidates or a peer override.')
        try:
            peer_override = parse_override(args.ticker, ' '.join(args.peer_override or ()), args.peer_rationale or '')
        except ValueError as error:
            parser.error(str(error))
    if args.price is not None and (not math.isfinite(args.price) or args.price <= 0):
        parser.error('--price must be finite and positive')
    try:
        cutoff = parse_cutoff(args.price_cutoff) if args.price_cutoff else None
    except ValueError as error:
        parser.error(str(error))

    forecast_assumptions = None
    if args.forecast_assumptions is not None:
        if args.mode != 'annual':
            parser.error('Choose annual reporting to use forecast assumptions.')
        try:
            data = (sys.stdin.read() if args.forecast_assumptions == '-'
                    else Path(args.forecast_assumptions).expanduser().read_bytes())
            forecast_assumptions = json.loads(data)
            parse_assumptions(forecast_assumptions)
        except (OSError, ValueError) as error:
            parser.error(f'Invalid forecast assumptions: {error}')

    valuation_policy = None
    if args.valuation_policy is not None:
        try:
            valuation_policy = parse_policy(json.loads(args.valuation_policy.expanduser().read_bytes()))
        except (OSError, ValueError) as error:
            parser.error(f'Invalid valuation policy: {error}')

    reviewed_instructions = None
    if args.reviewed_instructions is not None:
        from integrated_desk.assumption_chat import approved_inputs
        try:
            reviewed_instructions = approved_inputs(json.loads(args.reviewed_instructions.read_bytes()))
        except (OSError, ValueError) as error:
            parser.error(f'Invalid analyst instruction review: {error}')

    try:
        env = load_api_config(args.env_file)
    except ValueError as error:
        parser.error(str(error))
    key = env['gemini_key']
    user_agent = (env.get('SEC_USER_AGENT') or '').strip()
    if '@' not in user_agent:
        parser.error('Set SEC_USER_AGENT to an organization or contact name and email.')
    financial_key = (env.get('FINANCIAL_DATASETS_API_KEY') or '').strip()
    lseg_key = (env.get('LSEG_APP_KEY') or '').strip()
    wrds_user, wrds_password = (env.get(name, '') for name in ('WRDS_USERNAME', 'WRDS_PASSWORD'))
    desk = Desk(args.output.expanduser(), key=key, ua=user_agent,
                forbidden=(key, user_agent, financial_key, lseg_key, wrds_user, wrds_password))
    started = time.perf_counter()
    try:
        desk.execute(args.ticker, mode=args.mode, price=args.price, price_cutoff=cutoff,
                     price_calendar=args.price_calendar, peers=peers,
                     financial_datasets_api_key=financial_key, lseg_app_key=lseg_key,
                     wrds_credentials=(wrds_user, wrds_password) if wrds_user and wrds_password else None,
                     forecast_assumptions=forecast_assumptions, valuation_policy=valuation_policy,
                     reviewed_instructions=reviewed_instructions, peer_override=peer_override)
        return 0
    except PartFailure as error:
        print(f'{error.part} failed: {error.error}', file=sys.stderr)
        print(f'Run folder kept: {error.folder.resolve()}', file=sys.stderr)
        return 1
    except (OSError, ValueError) as error:
        print(f'Desk failed: {desk.redact(error)}', file=sys.stderr)
        return 1
    finally:
        print(f'Desk elapsed seconds: {time.perf_counter() - started:.2f}', flush=True)


if __name__ == '__main__':
    raise SystemExit(main())
