"""Bind analyst sign-off and a local publication to a saved research packet."""
from datetime import date
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile, TemporaryDirectory
from urllib.parse import urlsplit

from integrated_desk.evidence.quote_matching import direct_quote_matches
from .operating_model import number
from .research_packet import PACKET_NAME, load_object
from .thesis_tracking import validated_tracking


REVIEW_FILE = 'analyst_signoff.json'
REPORT_FILE = 'published_report.html'
RECEIPT_FILE = 'publication_receipt.json'
ANALYST_FIELDS = ('analyst_name', 'analyst_email', 'produced_on')
ANALYSIS_FIELDS = {'investment_analysis': 650, 'risk_analysis': 650, 'industry_description': 850,
                   'market_analysis': 650}
CERTIFICATION = ('I reviewed the supporting research and valuation. The investment views in this report reflect '
                 'my own judgment, and I take responsibility for the published conclusions.')


def sealed_packet(root):
    manifest = load_object(root / 'manifest.json')
    if manifest.get('status') not in ('completed', 'completed_with_limitations'):
        raise ValueError('Choose a completed research run with a manifest.')
    raw = (root / PACKET_NAME).read_bytes()
    fingerprint = sha256(raw).hexdigest()
    if fingerprint != manifest.get('artifacts', {}).get(PACKET_NAME):
        raise ValueError('The saved research packet does not match its run manifest.')
    packet = json.loads(raw)
    if packet.get('schema_version') not in (1, 2) or packet['company_profile']['ticker'] != manifest.get('ticker'):
        raise ValueError('The research packet version or issuer does not match this run.')
    if packet['schema_version'] == 2:
        from .model_evidence import validate
        validate(packet)
    return packet, fingerprint


def findings(packet):
    return packet['analyst_guardrails']['publication_review'].get('review_queue', {}).get('items', [])


def blockers(packet):
    guardrails = packet['analyst_guardrails']
    review = guardrails['publication_review']
    if guardrails.get('decision_status') != 'eligible_for_human_review':
        yield 'The saved run is withheld from recommendation review.'
    if not review.get('semantic_review_completed') or review.get('automated_status') != 'passed':
        yield 'The automated research and semantic checks must pass.'
    if review.get('manager_findings') or review.get('numeric_findings') or review.get('run_errors'):
        yield 'Resolve the saved narrative, numeric, or run findings in the research workflow.'
    if review.get('review_queue', {}).get('worksheet_reconciliation', {}).get('status') != 'passed':
        yield 'A passed worksheet reconciliation is required. Rerun older snapshots to create it.'
    for item in findings(packet):
        if item['severity'] == 'blocker':
            yield f"{item['id']} — {item['message']}"
    if not packet['market_data'].get('dated_close'):
        yield 'A dated reference close is required.'
    if packet['historical_financials'].get('mode', 'annual') != 'annual':
        yield 'The initiation report requires annual financials.'
    summary = packet['valuation'].get('summary') or {}
    if summary.get('status') != 'pending_analyst_review' or summary.get('weighted_indication') is None:
        yield 'A completed analyst methodology policy and weighted valuation indication are required.'


def template(packet, fingerprint):
    return {
        'schema_version': 1,
        'packet_sha256': fingerprint,
        'approved': False,
        'approved_on': '',
        **dict.fromkeys(ANALYST_FIELDS, ''),
        'rating': '',
        'target_price_usd': '',
        'horizon_months': None,
        'company_overview': '',
        **dict.fromkeys(ANALYSIS_FIELDS, ''),
        'peer_commentary': {},
        'investment_thesis': [],
        'risks': [],
        'catalysts': [],
        'earnings_call_quotes': [],
        'assumptions_rationale': '',
        'valuation_rationale': '',
        'dispositions': {
            item['id']: {'status': 'open', 'rationale': ''}
            for item in findings(packet)
        },
    }


def json_text(data):
    return json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + '\n'


def read_signoff(root, packet, fingerprint):
    path = root / REVIEW_FILE
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return template(packet, fingerprint), None
    decision = json.loads(raw)
    check_binding(decision, packet, fingerprint)
    validated_tracking(decision, packet, complete=False)
    validated_call_quotes(decision, packet)
    return decision, sha256(raw).hexdigest()


def validate_draft(decision, packet, fingerprint):
    check_binding(decision, packet, fingerprint)
    if not isinstance(decision['dispositions'], dict) or decision['dispositions'].keys() != {
        item['id'] for item in findings(packet)
    }:
        raise ValueError('Record dispositions against the findings in this run’s review queue.')
    for key, entry in decision['dispositions'].items():
        if (not isinstance(entry, dict) or entry.keys() != {'status', 'rationale'}
                or entry['status'] not in ('open', 'accepted_with_rationale', 'resolved')
                or not isinstance(entry['rationale'], str) or len(entry['rationale']) > 1400):
            raise ValueError(f'Enter a valid disposition and rationale for {key}.')
    for field in ('approved_on', 'rating', 'target_price_usd', 'company_overview',
                  'assumptions_rationale', 'valuation_rationale'):
        value = decision[field]
        if field == 'target_price_usd' and type(value) in (int, float):
            number(value, 'Target price')
        elif not isinstance(value, str) or len(value) > 1400:
            raise ValueError(f'Enter {field} as text of at most 1400 characters.')
    rows = decision['risks']
    if not isinstance(rows, list) or len(rows) > 5 or any(not isinstance(row, str) or len(row) > 1400 for row in rows):
        raise ValueError('Enter up to five risk entries of at most 1400 characters each.')
    tracking = validated_tracking(decision, packet, complete=False)
    if decision['horizon_months'] is not None and type(decision['horizon_months']) is not int:
        raise ValueError('Enter a whole number of months for the target horizon.')

    return {**decision, **tracking, **analyst_details(decision), **analyst_analysis(decision, packet),
            'earnings_call_quotes': validated_call_quotes(decision, packet),
            'approved': False}


def preview(packet, fingerprint, decision):
    from .published_report import render

    draft = validate_draft(decision, packet, fingerprint)
    if draft['target_price_usd'] != '':
        draft['target_price_usd'] = str(target_price(draft))
    return render(packet, draft, draft_blockers=list(blockers(packet)))


def save_review_draft(root, packet, fingerprint, decision):
    raw = json_text(validate_draft(decision, packet, fingerprint)).encode('utf-8')
    temporary = None
    try:
        with NamedTemporaryFile(dir=root, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(raw)
        temporary.replace(root / REVIEW_FILE)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return sha256(raw).hexdigest()


def prepare(root):
    packet, fingerprint = sealed_packet(root)
    path = root / REVIEW_FILE
    with path.open('x', encoding='utf-8', newline='\n') as stream:
        stream.write(json_text(template(packet, fingerprint)))
    return path, list(blockers(packet))


def narrative(value, field):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 1400:
        raise ValueError(f'Enter {field} in 1 to 1400 characters.')
    return value.strip()


def check_binding(decision, packet, fingerprint):
    fields = template(packet, fingerprint).keys()
    optional = {'earnings_call_quotes', 'peer_commentary', *ANALYST_FIELDS, *ANALYSIS_FIELDS}
    if not isinstance(decision, dict) or decision.keys() | optional != fields:
        raise ValueError('Use the fields in the generated analyst sign-off template.')
    if type(decision['schema_version']) is not int or decision['schema_version'] != 1 or decision['packet_sha256'] != fingerprint:
        raise ValueError('The sign-off belongs to a different research packet.')


def analyst_details(decision, *, approved_on=None):
    details = {}
    for key, label, limit in zip(ANALYST_FIELDS, ('analyst name', 'analyst email', 'production date'),
                                 (100, 254, 10), strict=True):
        value = decision.get(key, '')
        if not isinstance(value, str) or len(value.strip()) > limit or any(ord(char) < 32 for char in value):
            raise ValueError(f'Enter a valid {label}.')
        details[key] = value.strip()
        if approved_on and not details[key]:
            raise ValueError(f'Enter the {label} before certifying the report.')
    email = details['analyst_email']
    if email and not re.fullmatch(r'[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+', email):
        raise ValueError('Enter a valid analyst email address.')
    if value := details['produced_on']:
        try:
            produced = date.fromisoformat(value)
        except ValueError:
            raise ValueError('Enter the production date as YYYY-MM-DD.') from None
        if produced.isoformat() != value:
            raise ValueError('Enter the production date as YYYY-MM-DD.')
        if approved_on and produced < approved_on:
            raise ValueError('The production date must be on or after the analyst approval date.')
    return details


def analyst_analysis(decision, packet):
    result = {}
    for key, limit in ANALYSIS_FIELDS.items():
        value = decision.get(key, '')
        if not isinstance(value, str) or len(value.strip()) > limit:
            raise ValueError(f'Enter {key.replace("_", " ")} as text of at most {limit} characters.')
        result[key] = value.strip()
    selection = packet['analyst_guardrails']['publication_review'].get('peer_selection', {})
    commentary = decision.get('peer_commentary', {})
    if (not isinstance(commentary, dict) or commentary.keys() - set(selection.get('selected', []))
            or any(not isinstance(note, str) or len(note.strip()) > 220 for note in commentary.values())):
        raise ValueError('Enter up to 220 characters of overlap commentary for each selected peer.')
    result['peer_commentary'] = {ticker: note.strip() for ticker, note in commentary.items() if note.strip()}
    return result


def validated_call_quotes(decision, packet):
    rows = decision.get('earnings_call_quotes', [])
    if not isinstance(rows, list) or len(rows) > 2:
        raise ValueError('Enter up to two earnings call quotes.')
    result = []
    for index, row in enumerate(rows, 1):
        fields = {'quote': 400, 'transcript_excerpt': 1400, 'speaker': 100,
                  'call_date': 10, 'source_url': 500, 'locator': 150}
        optional = {'interpretation': 450, 'valuation_effect': 350}
        if not isinstance(row, dict) or row.keys() | optional.keys() != fields.keys() | optional.keys():
            raise ValueError(f'Complete the transcript fields for earnings call quote {index}.')
        item = {key: value.strip() if isinstance(value, str) else '' for key, value in row.items()}
        if any(not 0 < len(item[key]) <= limit for key, limit in fields.items()):
            raise ValueError(f'Complete the transcript fields within their length limits for quote {index}.')
        try:
            day = date.fromisoformat(item['call_date'])
            source = urlsplit(item['source_url'])
            if (day.isoformat() != item['call_date'] or item['call_date'] > packet['company_profile']['as_of'][:10]
                    or source.scheme != 'https' or not source.hostname or source.username is not None
                    or any(char.isspace() for char in item['source_url'])):
                raise ValueError
        except ValueError:
            raise ValueError(f'Enter a call date on or before the research date and an HTTPS transcript URL for quote {index}.') from None
        if not direct_quote_matches(item['quote'], item['transcript_excerpt']):
            raise ValueError(f'Earnings call quote {index} must appear verbatim and in context in the supplied transcript excerpt.')
        for key, limit in optional.items():
            if key in row:
                value = row[key]
                if not isinstance(value, str) or len(value.strip()) > limit:
                    raise ValueError(f'Enter {key.replace("_", " ")} for quote {index} in at most {limit} characters.')
                if value.strip():
                    item[key] = value.strip()
        result.append(item)
    return result


def target_price(decision):
    target = number(decision['target_price_usd'], 'Target price')
    if target < Decimal('0.01') or target != round(target, 2):
        raise ValueError('Enter a positive USD target price to the nearest cent.')
    return target


def validate_decision(decision, packet, fingerprint):
    check_binding(decision, packet, fingerprint)
    if decision['approved'] is not True:
        raise ValueError('Set approved to true after reviewing the sealed packet.')
    try:
        signed_on = date.fromisoformat(decision['approved_on'])
    except (TypeError, ValueError):
        raise ValueError('Enter approved_on as YYYY-MM-DD.') from None
    if signed_on.isoformat() != decision['approved_on'] or signed_on < date.fromisoformat(packet['company_profile']['as_of'][:10]):
        raise ValueError('Enter approved_on as a YYYY-MM-DD date on or after the research date.')
    if decision['rating'] not in ('Buy', 'Hold', 'Sell'):
        raise ValueError('Choose Buy, Hold, or Sell for the analyst rating.')
    target = target_price(decision)
    horizon = decision['horizon_months']
    if type(horizon) is not int or horizon < 1:
        raise ValueError('Enter a positive whole number of months for the target horizon.')

    result = {**decision, **analyst_details(decision, approved_on=signed_on), 'target_price_usd': f'{target:.2f}'}
    for key, value in analyst_analysis(decision, packet).items():
        if value:
            result[key] = value
        else:
            result.pop(key, None)
    if quotes := validated_call_quotes(decision, packet):
        result['earnings_call_quotes'] = quotes
    else:
        result.pop('earnings_call_quotes', None)
    for field in ('company_overview', 'assumptions_rationale', 'valuation_rationale'):
        result[field] = narrative(decision[field], field)
    result.update(validated_tracking(decision, packet, complete=True))
    risks = decision['risks']
    if not isinstance(risks, list) or not 1 <= len(risks) <= 5:
        raise ValueError('Enter one to five risks.')
    result['risks'] = [narrative(row, 'risk') for row in risks]
    expected_ids = {item['id'] for item in findings(packet)}
    dispositions = decision['dispositions']
    if not isinstance(dispositions, dict) or dispositions.keys() != expected_ids:
        raise ValueError('Record a disposition for every finding in this run’s review queue.')
    result['dispositions'] = {}
    for key, entry in dispositions.items():
        if (not isinstance(entry, dict) or entry.keys() != {'status', 'rationale'}
                or entry['status'] not in ('accepted_with_rationale', 'resolved')):
            raise ValueError(f'Complete the disposition for {key} before publication.')
        result['dispositions'][key] = {**entry, 'rationale': narrative(entry['rationale'], key)}
    return result


def publish(root, decision=None):
    from .published_report import render

    packet, fingerprint = sealed_packet(root)
    if reasons := list(blockers(packet)):
        raise ValueError('Publication is blocked:\n- ' + '\n- '.join(reasons))
    if decision is None:
        decision = load_object(root / REVIEW_FILE)
    decision = validate_decision(decision, packet, fingerprint)
    approval = json_text(decision)
    approval_digest = sha256(approval.encode('utf-8')).hexdigest()
    parent = root / 'publication'
    target = parent / approval_digest
    if target.is_dir():
        return existing_publication(root, approval_digest, fingerprint)
    html = render(packet, decision, approval_digest)
    receipt = json_text({'decision': decision, 'approval_sha256': approval_digest,
                         'report_sha256': sha256(html.encode('utf-8')).hexdigest()})
    parent.mkdir(exist_ok=True)
    outputs = {REPORT_FILE: html, RECEIPT_FILE: receipt}
    with TemporaryDirectory(dir=parent) as work:
        bundle = Path(work) / 'bundle'
        bundle.mkdir()
        for name, content in outputs.items():
            (bundle / name).write_text(content, encoding='utf-8', newline='\n')
        try:
            bundle.rename(target)
        except OSError:
            if not target.is_dir():
                raise
            return existing_publication(root, approval_digest, fingerprint)
    return target / REPORT_FILE


def existing_publication(root, revision, fingerprint):
    # A report already bound to this sign-off keeps its original edition
    # even after a renderer update.
    try:
        published_artifact(root, revision, fingerprint)
    except (OSError, ValueError):
        raise ValueError('An existing publication for this sign-off has different artifacts.') from None
    return root / 'publication' / revision / REPORT_FILE


def published_artifact(root, revision, fingerprint):
    directory = root / 'publication' / revision
    if directory.resolve().parent != root / 'publication':
        raise ValueError('The published report escapes the run folder.')
    receipt = load_object(directory / RECEIPT_FILE)
    decision = receipt.get('decision', {})
    if (decision.get('packet_sha256') != fingerprint or decision.get('approved') is not True
            or receipt.get('approval_sha256') != revision
            or sha256(json_text(decision).encode('utf-8')).hexdigest() != revision):
        raise ValueError('The published report does not match the saved approval.')
    path = directory / REPORT_FILE
    if path.resolve().parent != directory:
        raise ValueError('The published report escapes its publication folder.')
    html = path.read_bytes()
    if sha256(html).hexdigest() != receipt.get('report_sha256'):
        raise ValueError('The published report does not match the publication receipt.')
    return decision, html.decode('utf-8')
