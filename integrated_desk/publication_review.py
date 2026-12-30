"""Explain publication blockers using this run's structured evidence."""
from .research_packet import load_object
from .review_queue import QUEUE_VERSION, build as build_review_queue
from .worksheet import decision_blockers


def review(root):
    team = load_object(root / 'team/run_status.json')
    manager = load_object(root / 'team/review_final.json')
    verifier = load_object(root / 'team/verifier_output.json')
    worksheet = load_object(root / 'worksheet/worksheet.json')
    peers = load_object(root / 'inputs/peer_selection.json')
    methods = worksheet.get('decision_valuations', {})
    model = worksheet.get('operating_model', {})
    inputs = decision_blockers(worksheet)
    if not (root / 'inputs/closing_price.json').is_file():
        inputs['reference_close'] = 'A dated reference close was not saved. Scenario prices alone do not establish market upside.'
    if reason := methods.get('market_comparables', {}).get('reason'):
        inputs['market_comparables'] = reason
    if reason := model.get('blocker') or model.get('scenarios', {}).get('base', {}).get('dcf', {}).get('blocker'):
        inputs['operating_model'] = reason
    enterprise = worksheet.get('enterprise_comparables', {})
    if reason := enterprise.get('blocker'):
        inputs['enterprise_comparables'] = reason
    inputs.update({key: method['blocker'] for key, method in enterprise.get('methods', {}).items()
                   if method.get('blocker')})
    inputs.update({f'EV bridge for {ticker}': reason
                   for ticker, reason in enterprise.get('peer_blockers', {}).items()})
    if reason := peers.get('blocker'):
        inputs['peer_selection'] = reason
    summary = worksheet.get('valuation_summary', {})
    inputs.update({f"{summary['methods'][key]['label']} weighting": reason
                   for key, reason in summary.get('selected_method_blockers', {}).items()})

    numeric = []
    for mark in verifier.get('marks', []):
        if mark['mark'] == 'correct':
            continue
        numeric.append({
            'claim_id': mark['id'], 'status': mark['mark'], 'reason': mark.get('reason'),
            'code_status': mark.get('code_status'), 'semantic_status': mark.get('semantic_status'),
            'has_correction': mark.get('correction') is not None,
        })
    result = {
        'publication_status': 'draft',
        'approval': 'Analyst sign-off is pending for the assumptions, rating, and valuation conclusion.',
        'automated_status': team.get('status'),
        'semantic_review_completed': verifier.get('semantic_completed', False),
        'manager_findings': {section: findings for section, findings in manager.items() if findings},
        'numeric_findings': numeric,
        'run_errors': team.get('errors', []),
        'input_blockers': inputs,
        'peer_selection': peers,
    }
    if load_object(root / 'inputs/desk_input.json').get('review_queue_version') in (1, QUEUE_VERSION):
        result['review_queue'] = build_review_queue(root, worksheet)
    return result


def render(data):
    def clean(value):
        # Review notes are data. Render them as single lines and escape markup.
        return ' '.join(str(value).split()).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')

    lines = ['## Publication review', '', '**Status: Draft.** ' + data['approval'], '']
    if not data['semantic_review_completed']:
        lines += ['- Independent semantic review did not complete.']
    if data['run_errors']:
        lines += ['- Run errors: ' + '; '.join(clean(error) for error in data['run_errors'])]
    for section, findings in data['manager_findings'].items():
        lines += [f'- **{clean(section)}:** ' + '; '.join(clean(finding) for finding in findings)]
    findings = data['numeric_findings']
    if findings:
        lines += ['', '### Numeric claims requiring review', '']
        for item in findings[:12]:
            label = 'Correction recorded' if item['has_correction'] else 'Unresolved'
            lines += [f"- **{clean(item['claim_id'])} · {label}:** {clean(item['reason'] or item['status'])}"]
        if len(findings) > 12:
            lines += ['- Additional numeric findings are recorded in the Analyst Research Packet.']
    if data['input_blockers']:
        lines += ['', '### Missing or unavailable inputs', '']
        for key, reason in data['input_blockers'].items():
            lines += [f"- **{key.replace('_', ' ').capitalize()}:** {clean(reason)}"]
    if queue := data.get('review_queue'):
        lines += ['', '### Analyst Guardrails review queue', '']
        reconciliation = queue['worksheet_reconciliation']['status']
        lines.append(f'Worksheet-to-model reconciliation **{reconciliation}**.')
        for item in queue['items']:
            label = {'blocker': 'Blocker', 'review': 'Analyst review'}[item['severity']]
            lines.append(f"- **{label}** · {clean(item['message'])}")
    if selected := data['peer_selection'].get('selected'):
        lines += ['', '### Peer selection', '']
        records = data['peer_selection']['candidates']
        for ticker in selected:
            entry = records[ticker]
            profile = entry['profile']
            industry = profile.get('industry') or profile.get('sic_description') or 'Industry cohort'
            score = f"similarity score {entry['score']:.2f}/100" if entry.get('score') is not None else 'analyst override'
            lines += [f"- **{ticker}** · {clean(industry)} · {score} "
                      f"· trading session {entry['trading_date']}."]
            if shared := entry.get('shared_business_lines'):
                lines.append(f"  - Shared business lines: {clean(', '.join(shared))}.")
            elif qualification := entry.get('qualification'):
                lines.append(f"  - {clean(qualification)}.")
        lines += ['- The packet records factor scores, source gaps, and rejected candidates.']
    if override := data['peer_selection'].get('analyst_override'):
        lines += [f"- **Analyst peer override** · {clean(', '.join(override['tickers']))} · {clean(override['rationale'])}"]
    if issues := data['peer_selection'].get('source_issues'):
        lines += ['', '### Peer data gaps', '']
        lines += [f'- {clean(issue)}' for issue in issues[:6]]
        if len(issues) > 6:
            lines += ['- Additional peer data gaps are recorded in the Analyst Research Packet.']
    return lines
