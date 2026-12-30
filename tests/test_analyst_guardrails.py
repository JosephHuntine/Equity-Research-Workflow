"""Real CrewAI Flow + SDK boundary stubs; no SEC/model requests or .env reads."""
from copy import deepcopy
from datetime import datetime, timedelta
import contextlib
import io
import json
from pathlib import Path
import tempfile
import shutil
from types import SimpleNamespace
import unittest
from desk import main as desk_main
from unittest.mock import patch

from integrated_desk.agents.analyst_guardrails import EquityTeamFlow, VerificationFlow, Runtime, copy_saved_run
from integrated_desk.evidence.desk_verifier import report_numbers
from equity_desk import save_json
from integrated_desk.agents.research_roles import RESEARCH, FINANCIAL, ADVISOR, MANAGER, PARTS
from integrated_desk.agents.team_runtime import SingleCalls, unique_folder
from tests.test_research_roles import FixtureDesk,quarter_claims


class ToolDesk(FixtureDesk):
    def step1(self): save_json(self.folder()/'company.json',self.company())
    def step2(self): save_json(self.folder()/'selected_filings.json',self.selections())
    def step3(self): print('Saved fixture filing texts.')
    def step4(self): save_json(self.folder()/'facts.json',self.facts())
    def step5(self): print('Fixture Python ratios are already saved.')
    def step6(self): print('Fixture quarter source lines are already saved.')
    def step7(self): print('Fixture peers are already saved.')


class Response:
    def __init__(self,value):
        self.id='fixture-response'
        self.model='gemini-3.5-flash-lite'
        self.choices=[SimpleNamespace(finish_reason='stop',message=SimpleNamespace(
            content=json.dumps(value),tool_calls=None,refusal=None))]


class Provider:
    def __init__(self,repair=False,broken_role=None):
        self.requests=[]
        self.repair=repair
        self.broken_role=broken_role
        self.manager_calls=0
        self.chat=SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self,**kwargs):
        self.requests.append(deepcopy(kwargs))
        instructions=kwargs['messages'][0]['content']
        packet=json.loads(kwargs['messages'][1]['content'])
        if 'You are the Verifier' in instructions:
            return Response({'checks':[{'id':key,'status':'correct','reason':'Meaning and definition match.',
                'replacement':None,'ratio_replacement':None} for key in packet['expected_output']['number_ids']]})
        role=next(role for role in (RESEARCH,FINANCIAL,ADVISOR,MANAGER) if 'You are the '+role+'.' in instructions)
        if role==self.broken_role: raise RuntimeError('fixture outage')
        if role==MANAGER:
            self.manager_calls+=1
            return Response({'checks':[{'part':title,'passed':not(self.repair and self.manager_calls==1 and title==PARTS[1]),
                'issues':['Retain the execution-risk condition.'] if self.repair and self.manager_calls==1 and title==PARTS[1] else []} for title in PARTS]})
        if role==RESEARCH:
            self.assert_context(packet,{'business','mda','release'})
            source=next(s for s in packet['context']['business'] if 'subscription' in s['quote'])
            return Response({'parts':[{'title':title,'claims':[{'text':('Insight: Recurring subscriptions support revenue visibility, subject to renewals.' if title == PARTS[0] else 'The business uses a subscription model.'),
                'evidence':[{'source_id':source['source_id'],'quote':source['quote']}],'calculation_ids':[]}]}
                for title in packet['expected_output']['parts']],'metric_ids':[]})
        if role==FINANCIAL:
            self.assert_context(packet,{'facts','ratios','quarter','peers','definitions','price'})
            source=next(s for s in packet['context']['ratios'] if s['source_id']=='ratio:subject:operating_margin_pct')
            return Response({'parts':[{'title':PARTS[2],'claims':[{'text':'Insight: The cited operating margin supports profitability if the cost mix holds.',
                'evidence':[{'source_id':source['source_id'],'quote':source['quote']}],
                'calculation_ids':[source['source_id']]},*quarter_claims(packet)]}],'metric_ids':packet['expected_output']['required_metric_ids']})
        self.assert_context(packet,{'research_analyst','financial_analyst'})
        return Response({'thesis':'The cited business model and profitability support the thesis, subject to execution risk.',
            'recommendation':'Hold','deciding_metric_id':'ratio:subject:operating_margin_pct',
            'rationale':'Insight: Reassess the recommendation if the operating margin falls as costs rise.'})

    @staticmethod
    def assert_context(packet,expected):
        if set(packet)!= {'task','context','expected_output'} or set(packet['context'])!=expected:
            raise AssertionError('Unexpected state leaked into role context.')


class FlowTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.folder=Path(self.temp.name)
        self.enterContext(patch('integrated_desk.market_history.market_daily_closes', side_effect=lambda symbol, start, end: (
            {'symbol': symbol, 'currency': 'USD', 'exchangeTimezoneName': 'America/New_York',
             'instrumentType': 'EQUITY', 'fullExchangeName': 'Synthetic exchange'},
            [(end - timedelta(days=1), '60'), (end, '75')],
        )))
    def tearDown(self): self.temp.cleanup()

    def run_flow(self,provider=None):
        provider=provider or Provider()
        def factory(args):
            desk=ToolDesk(self.folder); desk.args=args
            return desk
        runtime=Runtime('fixture-key',None,calls_factory=lambda folder:SingleCalls('fixture-key',folder,client=provider),desk_factory=factory)
        flow=EquityTeamFlow(runtime)
        with contextlib.redirect_stdout(io.StringIO()):
            result=flow.kickoff(inputs={'ticker':'TEST','peers':['PEER'],'price':60})
        return flow,provider,result

    def test_real_flow_has_fixed_order_no_router_and_mandatory_verifier(self):
        flow,provider,result=self.run_flow()
        self.assertEqual(flow.state.node_order,['Steps',RESEARCH,FINANCIAL,ADVISOR,MANAGER,'Verifier'])
        self.assertTrue(Path(result).is_file())
        self.assertIsNone(flow.memory)
        batches=flow.state.outputs['Verifier']['batch_count']
        self.assertEqual(flow.state.call_counts,{RESEARCH:1,FINANCIAL:1,ADVISOR:1,MANAGER:1,'Verifier':batches})
        self.assertEqual(len(provider.requests),4+batches)
        for request in provider.requests:
            self.assertNotIn('tools',request)
            self.assertNotIn('previous_response_id',request)
            self.assertNotIn('store',request)
            self.assertFalse(request['stream'])
            self.assertEqual(len(request['messages']),2)
            self.assertEqual(request['messages'][0]['role'],'system')
        self.assertEqual(set(flow._definition.methods),{'steps','research_analyst','financial_analyst','investment_advisor','strategy_manager','verifier'})

    def test_missing_manager_review_cannot_be_a_pass(self):
        flow, _, _ = self.run_flow()
        result = flow.state.outputs['Verifier']
        (self.folder / 'review_final.json').unlink()
        with (patch('integrated_desk.agents.analyst_guardrails.Verifier.run', return_value=result),
              patch('integrated_desk.agents.analyst_guardrails.audit'), contextlib.redirect_stdout(io.StringIO())):
            flow._runtime.verifier(flow.state)
        self.assertEqual(flow.state.outputs['Run Status']['status'], 'needs_review')

    def test_verified_advisor_rating_reaches_joined_final_report(self):
        from integrated_desk.pipeline import Desk

        flow, _, _ = self.run_flow()
        self.assertEqual(flow.state.outputs['Run Status']['status'], 'passed')
        def collect_live(root, shared, ticker, mode, price, key):
            self.assertEqual((ticker, mode, price), ('TEST', 'annual', 75))
            self.assertEqual(shared.index, {})
            shutil.copytree(self.folder, root / 'team')

        receipt = {'ticker': 'TEST', 'close': '75', 'trading_date': '2026-01-02',
                   'source': 'Fixture market feed', 'adjusted': False}
        fixed_time = datetime.fromisoformat('2026-02-17T15:00:00-05:00')
        with (tempfile.TemporaryDirectory() as output, contextlib.redirect_stdout(io.StringIO()),
              patch('integrated_desk.pipeline.datetime') as clock,
              patch('closing_price.read_us_close', return_value=receipt) as close):
            clock.now.return_value = fixed_time
            desk = Desk(output, backend=SimpleNamespace(team=collect_live))
            joined = desk.execute('TEST')
            close.assert_called_once()
            self.assertEqual(json.loads((joined / 'inputs/closing_price.json').read_bytes()), receipt)
            self.assertEqual(desk.order, ['Inputs', 'Analyst Guardrails', 'Valuation', 'Report'])
            final = (joined / 'final_report.md').read_text(encoding='utf-8')
            status = json.loads((joined / 'status.json').read_text(encoding='utf-8'))
            self.assertEqual(status['status'], 'completed')
            self.assertIn('**Hold**', final)
            self.assertIn('Deciding number:', final)
            self.assertIn('## Worksheet', final)
            self.assertIn('## Publication review', final)
            self.assertNotIn('Statement facts and calculator arithmetic', final)
            self.assertNotIn('\nDefinition:', final)
            self.assertEqual(status['client_view'], 'withheld')
            self.assertEqual(status['client_recommendation_status'], 'withheld')
            self.assertIn('close_age', status['decision_blockers'])
            self.assertIn('Analyst Guardrails review queue', final)

            packet_path = joined / 'research_packet.json'
            packet = json.loads(packet_path.read_bytes())
            self.assertEqual(packet['schema_version'], 2)
            self.assertEqual(packet['company_profile']['ticker'], 'TEST')
            self.assertEqual(packet['market_data']['dated_close'], receipt)
            self.assertEqual(packet['market_data']['stock_history']['reference_reconciliation']['difference_usd'], '0')
            self.assertEqual(packet['artifacts']['stock_history'], 'inputs/stock_history.json')
            self.assertEqual(packet['historical_financials'], json.loads((joined / 'team/facts.json').read_bytes()))
            self.assertEqual(packet['thesis']['draft_rating'], 'Hold')
            self.assertEqual(packet['thesis']['analyst_approval'], 'pending')
            self.assertIsNone(packet['valuation']['target_price'])
            self.assertIn('operating_forecast', packet['blockers'])
            queue = packet['analyst_guardrails']['publication_review']['review_queue']
            self.assertEqual(queue['worksheet_reconciliation']['status'], 'passed')
            self.assertTrue(any(item['id'] == 'close_age' for item in queue['items']))
            ratios = [claim for claim in packet['evidence'] if claim['claim_type'] == 'Calculated Metric']
            self.assertTrue(ratios)
            self.assertTrue(ratios[0]['calculation']['expression'])
            self.assertTrue(all(claim['status'] == 'VERIFIED' for claim in ratios))

            from web_server import Jobs
            jobs = Jobs(output)
            report_id = jobs.latest()['id']
            self.assertEqual(json.loads(jobs.packet(report_id)), packet)
            self.assertEqual(jobs.review(report_id)['packet'], packet)
            close_claim = next(row for row in packet['evidence'] if row['claim_id'] == 'market:reference_close')
            self.assertEqual(close_claim['status'], 'UNRESOLVED')
            self.assertIn('older than the research date', close_claim['review_note'])
            packet_path.write_text('{}', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'integrity check'):
                jobs.packet(report_id)

    def test_assumptions_reach_forecast_report_and_packet(self):
        from integrated_desk.pipeline import Desk
        from integrated_desk.storage import put
        from tests.test_linked_statements import financed_inputs, sources

        self.run_flow()
        def collect_live(root, shared, ticker, mode, price, key):
            shutil.copytree(self.folder, root / 'team')
            raw_path = root / 'team/companyfacts_raw.json'
            raw = json.loads(raw_path.read_bytes())
            _, opening = sources()
            balance = opening['facts']['us-gaap']
            balance['Assets']['units']['USD'][0]['val'] = 210
            balance['PropertyPlantAndEquipmentNet']['units']['USD'][0]['val'] = 30
            for tag, data in balance.items():
                raw['facts']['us-gaap'].setdefault(tag, data)
            put(raw_path, raw)

        config = financed_inputs()
        config['scenarios']['base']['terminal_growth'] = '0.045'
        config['scenarios']['bull']['terminal_growth'] = '0.055'
        policy = {'dcf': {'weight_pct': 100, 'rationale': 'Cash flow reconciles to the operating forecast.'}}
        with tempfile.TemporaryDirectory() as output, contextlib.redirect_stdout(io.StringIO()):
            desk = Desk(output, backend=SimpleNamespace(team=collect_live))
            run = desk.execute('TEST', price=75, forecast_assumptions=config, valuation_policy=policy)
            packet = json.loads((run / 'research_packet.json').read_bytes())
            worksheet = json.loads((run / 'worksheet/worksheet.json').read_bytes())
            dashboard = packet['market_data']['dashboard_metrics']
            self.assertEqual(dashboard['market_cap']['blocker'], packet['blockers']['dashboard_market_cap'])
            self.assertEqual(packet['assumptions']['operating_model'], config)
            self.assertEqual(packet['valuation']['dcf']['base'],
                             worksheet['operating_model']['scenarios']['base']['dcf'])
            self.assertIn('implied_price', packet['valuation']['dcf']['base'])
            self.assertIn('reverse_dcf', packet['blockers'])
            self.assertNotIn('operating_forecast', packet['blockers'])
            self.assertNotIn('linked_statements', packet['blockers'])
            self.assertEqual(packet['forecasts']['linked_statements']['scenarios']['base']['rows'][0]['balance_sheet']['debt'], '60')
            self.assertEqual(json.loads((run / 'inputs/valuation_policy.json').read_bytes()), policy)
            summary = packet['valuation']['summary']
            self.assertEqual(summary, worksheet['valuation_summary'])
            self.assertEqual(summary['status'], 'pending_analyst_review')
            self.assertIsNone(summary['reference_close'])
            self.assertIsNone(packet['valuation']['target_price'])
            from web_server import Jobs
            self.assertEqual(Jobs(output).summary(run)['valuation_summary'], summary)
            draft = (run / 'final_report.md').read_text(encoding='utf-8')
            self.assertIn('Weighted indication', draft)
            self.assertIn('Operating forecast and discounted cash flow', draft)
            self.assertIn('Cutting terminal growth', draft)
            self.assertEqual(packet['thesis']['draft_rating'], 'Hold')
            queue = packet['analyst_guardrails']['publication_review']['review_queue']
            self.assertEqual(queue['model_bridge_reconciliation']['status'], 'passed')
            finding = next(item for item in queue['items'] if item['id'] == 'terminal_growth_downside')
            self.assertEqual(finding['severity'], 'review')
            self.assertEqual(finding['details']['base_price'], packet['valuation']['dcf']['base']['implied_price'])

            legacy_config = {key: value for key, value in config.items() if key != 'financing'}
            independent = desk.execute('TEST', price=75, forecast_assumptions=legacy_config)
            self.assertNotEqual(independent, run)
            self.assertFalse((independent / 'inputs/valuation_policy.json').exists())
            browser_packet = json.loads((independent / 'research_packet.json').read_bytes())
            self.assertIn('linked_statements', browser_packet['blockers'])
            self.assertEqual(Jobs(output).summary(independent)['valuation_summary']['status'], 'pending_policy')

    def test_corrected_mark_does_not_approve_advisor_for_release(self):
        flow, _, _ = self.run_flow()
        self.assertEqual(flow.state.outputs['Run Status']['advisor']['release_status'],
                         'approved_for_research_report')
        result = deepcopy(flow.state.outputs['Verifier'])
        result['marks'][0].update(mark='wrong', correction='100')
        # A correction can leave zero unresolved numbers, but the original
        # draft still has a non-correct mark and cannot pass the Desk hook.
        self.assertEqual(result['unresolved_count'], 0)
        with (patch('integrated_desk.agents.analyst_guardrails.Verifier.run', return_value=result),
              patch('integrated_desk.agents.analyst_guardrails.audit'), contextlib.redirect_stdout(io.StringIO())):
            flow._runtime.verifier(flow.state)
        status = flow.state.outputs['Run Status']
        self.assertEqual(status['status'], 'needs_review')
        self.assertTrue(status['advisor']['generated'])
        self.assertEqual(status['advisor']['release_status'], 'provisional')
        self.assertFalse(status['advisor']['verifier_clear'])

    def test_publish_approved_packet_from_normal_run(self):
        from integrated_desk.pipeline import Desk
        from integrated_desk.publication import prepare, publish, sealed_packet, RECEIPT_FILE
        from integrated_desk.storage import digest, put
        from tests.test_operating_model import inputs

        self.run_flow()

        def collect_live(root, shared, ticker, mode, price, key):
            shutil.copytree(self.folder, root / 'team')

        config = inputs()
        config['scenarios']['base']['terminal_growth'] = '0.045'
        config['scenarios']['bull']['terminal_growth'] = '0.055'
        policy = {'dcf': {'weight_pct': 100, 'rationale': 'Cash flow reflects reinvestment needs.'}}
        receipt = {'ticker': 'TEST', 'close': '75', 'trading_date': '2026-02-13',
                   'source': 'Fixture market feed', 'adjusted': False}
        with (tempfile.TemporaryDirectory() as output, contextlib.redirect_stdout(io.StringIO()),
              patch('integrated_desk.pipeline.datetime') as clock,
              patch('closing_price.read_us_close', return_value=receipt)):
            clock.now.return_value = datetime.fromisoformat('2026-02-17T15:00:00-05:00')
            run = Desk(output, backend=SimpleNamespace(team=collect_live)).execute(
                'TEST', forecast_assumptions=config, valuation_policy=policy)
            packet, _ = sealed_packet(run)
            claims = {claim['claim_id']: claim for claim in packet['evidence']}
            weighted = claims['model:weighted_valuation']
            self.assertEqual(weighted['status'], 'VERIFIED')
            self.assertEqual(weighted['calculation']['value'], packet['valuation']['summary']['weighted_indication'])
            self.assertEqual(weighted['evidence'][0]['claim_ids'], ['model:base:dcf'])
            base = claims['model:base:dcf']
            self.assertEqual(base['claim_type'], 'Analyst Estimate')
            self.assertIn('model:opening_revenue', base['evidence'][0]['claim_ids'])
            self.assertEqual(claims['model:base:wacc']['claim_type'], 'Analyst Assumption')
            self.assertTrue(claims['model:opening_revenue']['evidence'][0]['filing'])
            review_path, problems = prepare(run)
            self.assertEqual(problems, [])
            with self.assertRaisesRegex(ValueError, 'approved to true'):
                publish(run)
            decision = json.loads(review_path.read_bytes())
            self.assertIn('terminal_growth_downside', decision['dispositions'])
            decision.update(approved=True, approved_on='2026-02-17', rating='Hold', target_price_usd='90',
                            analyst_name='Test Analyst', analyst_email='analyst@example.test', produced_on='2026-02-18',
                            horizon_months=12, company_overview='Subscription software.',
                            investment_thesis=['Scaling subscriptions <supports> margins.'],
                            risks=['Renewal demand may soften.'],
                            assumptions_rationale='The forecast uses the annual operating basis.',
                            valuation_rationale='The target reflects the reviewed cash flow range.')
            quote = {'quote': 'Renewals held steady <year over year>.',
                     'transcript_excerpt': 'We saw consistent demand. Renewals held steady <year over year>.',
                     'speaker': 'Alex Lee, CEO', 'call_date': '2026-02-13',
                     'source_url': 'https://example.com/earnings-call', 'locator': 'Prepared remarks'}
            decision['earnings_call_quotes'] = [quote]
            put(review_path, decision)
            with self.assertRaisesRegex(ValueError, 'must appear verbatim'):
                publish(run, {**decision, 'earnings_call_quotes': [{**quote, 'quote': 'Renewals rose.'}]})
            with self.assertRaisesRegex(ValueError, 'disposition'):
                publish(run)
            decision['dispositions']['terminal_growth_downside'] = {
                'status': 'accepted_with_rationale',
                'rationale': 'The target stays toward the low end of the reviewed cash flow range.',
            }
            decision['dispositions']['market_margin_countercase'] = {
                'status': 'accepted_with_rationale',
                'rationale': 'Reviewed the difference between the market-implied margin and the synthetic base case.',
            }
            put(review_path, decision)
            packet_path = run / 'research_packet.json'
            draft_path = run / 'final_report.md'
            before = {path: digest(path) for path in (packet_path, draft_path, run / 'manifest.json')}
            published = publish(run)
            self.assertEqual(publish(run), published)
            with patch('integrated_desk.published_report.render', side_effect=AssertionError('Published edition was rebuilt')):
                self.assertEqual(publish(run), published)
            self.assertEqual({path: digest(path) for path in before}, before)
            html = published.read_text(encoding='utf-8')
            self.assertIn('Scaling subscriptions &lt;supports&gt; margins.', html)
            cover, remaining = html.split('</section>', 1)
            narrative, financials = cover.split('<div class="cover-data">', 1)
            self.assertLess(narrative.index('Company overview'), narrative.index('Investment overview'))
            self.assertLess(narrative.index('Investment overview'), narrative.index('Key risks'))
            self.assertIn('<figcaption><strong>Stock performance</strong>', financials)
            self.assertIn('<caption>Key financial data</caption>', financials)
            self.assertNotIn('Subscription software.', remaining)
            self.assertNotIn('Scaling subscriptions &lt;supports&gt; margins.', remaining)
            self.assertIn('20.00%', html)
            self.assertIn('Reported Fact', html)
            self.assertIn('Analyst Assumption', html)
            self.assertIn('Stock performance', html)
            self.assertIn('Price change 25.00%', html)
            self.assertIn('Financial statement and model appendix', html)
            self.assertIn('Model evidence · USD per share', html)
            self.assertIn('Weighted valuation indication', html)
            self.assertIn('Renewals held steady &lt;year over year&gt;.', html)
            self.assertIn('Alex Lee, CEO · 2026-02-13', html)
            self.assertNotIn('We saw consistent demand.', html)
            self.assertIn('Unlevered free cash flow', html)
            self.assertIn('Market-implied', html)
            self.assertIn('analyst@example.test', html)
            self.assertIn('Report produced 2026-02-18', html)
            self.assertGreater(html.index('Human analyst certification'), html.index('Analyst approval SHA-256'))
            with self.assertRaisesRegex(ValueError, 'analyst email'):
                publish(run, {**decision, 'analyst_email': ''})
            sealed = json.loads((published.parent / RECEIPT_FILE).read_bytes())
            self.assertEqual(sealed['decision']['earnings_call_quotes'], [quote])
            self.assertEqual(sealed['decision']['packet_sha256'], before[packet_path])
            self.assertEqual(sealed['report_sha256'], digest(published))
            published.write_text('changed', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'different artifacts'):
                publish(run)
            manifest_path = run / 'manifest.json'
            manifest = json.loads(manifest_path.read_bytes())
            packet['valuation']['summary']['weighted_indication'] = '9999'
            put(packet_path, packet)
            manifest['artifacts']['research_packet.json'] = digest(packet_path)
            put(manifest_path, manifest)
            with self.assertRaisesRegex(ValueError, 'underlying methods and weights'):
                sealed_packet(run)
            packet_path.write_text('{}', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'run manifest'):
                publish(run)

    def test_saved_inputs_outputs_report_header_and_every_tool(self):
        flow,_,_=self.run_flow()
        nodes=self.folder/'nodes'
        for stage in ['steps','research_analyst_1','financial_analyst_1','investment_advisor_1','strategy_manager_1','verifier_1']:
            self.assertTrue((nodes/(stage+'_input.json')).exists(),stage)
            self.assertTrue((nodes/(stage+'_output.json')).exists(),stage)
        for step in range(1,8):
            self.assertTrue((nodes/f'step_{step}_input.json').exists())
            self.assertTrue((nodes/f'step_{step}_output.json').exists())
        report=(self.folder/'report.md').read_text(encoding='utf-8')
        verified=(self.folder/'verified_report.md').read_text(encoding='utf-8')
        self.assertEqual(report.splitlines()[0],verified.splitlines()[0])
        self.assertTrue(verified.splitlines()[2].startswith('| ID |'))
        for title in PARTS: self.assertEqual(report.count('## '+title+'\n'),1)
        for path in nodes.glob('*.json'): self.assertNotIn('fixture-key',path.read_text(encoding='utf-8'))
        self.assertTrue(all(row['mark']=='correct' for row in flow.state.outputs['Verifier']['marks']))
        self.assertTrue((self.folder/'facts.json').exists())

    def test_repair_schedule_bounds_calls_and_refreshes_advisor_once(self):
        flow,provider,_=self.run_flow(Provider(repair=True))
        self.assertEqual(flow.state.node_order,['Steps',RESEARCH,FINANCIAL,ADVISOR,MANAGER,'Verifier'])
        self.assertEqual(flow.state.call_counts[RESEARCH],2)
        self.assertEqual(flow.state.call_counts[ADVISOR],2)
        self.assertEqual(flow.state.call_counts[MANAGER],2)
        self.assertEqual(flow.state.call_counts[FINANCIAL],1)
        self.assertEqual(flow.state.call_counts['Verifier'],flow.state.outputs['Verifier']['batch_count'])
        self.assertLessEqual(max(n for role,n in flow.state.call_counts.items() if role!='Verifier'),2)
        request=json.loads((self.folder/'nodes/research_analyst_2_input.json').read_text(encoding='utf-8'))
        self.assertEqual(request['packet']['expected_output']['parts'],[PARTS[1]])

    def test_verifier_still_runs_after_failed_role_and_failed_manager(self):
        flow,_,_=self.run_flow(Provider(broken_role=MANAGER))
        self.assertEqual(flow.state.node_order[-1],'Verifier')
        self.assertTrue((self.folder/'verified_report.md').exists())
        self.assertEqual(flow.state.call_counts[MANAGER],2)
        self.assertEqual(flow.state.call_counts['Verifier'],flow.state.outputs['Verifier']['batch_count'])
        report = (self.folder / 'report.md').read_text(encoding='utf-8')
        self.assertIn('Provisional advisor assessment', report)
        self.assertIn('**Hold**', report)

    def test_unmatched_citation_is_withheld_from_report_and_preserved_in_audit(self):
        class BadCitationProvider(Provider):
            def create(self, **kwargs):
                response = super().create(**kwargs)
                if 'You are the Research Analyst.' not in kwargs['messages'][0]['content']:
                    return response
                payload = json.loads(response.choices[0].message.content)
                for part in payload['parts']:
                    if part['title'] == PARTS[0]:
                        claim = part['claims'][0]
                        claim['text'] = 'Insight: An unsupported driver explains the result.'
                        claim['evidence'][0]['quote'] = 'This quotation is absent from the filing.'
                return Response(payload)

        flow, _, _ = self.run_flow(BadCitationProvider())
        for name in ('report.md', 'verified_report.md'):
            report = (self.folder / name).read_text(encoding='utf-8')
            self.assertIn('Claim withheld', report)
            self.assertNotIn('An unsupported driver', report)
            self.assertNotIn('This quotation is absent', report)
        self.assertIn('An unsupported driver', (self.folder / 'research_analyst.json').read_text(encoding='utf-8'))
        self.assertNotEqual(flow.state.outputs['Run Status']['status'], 'passed')
        self.assertEqual(flow.state.node_order[-1], 'Verifier')

    def test_narrative_evidence_tracks_partial_rejected_and_unavailable_sources(self):
        from integrated_desk.research_packet import narrative_claims
        from integrated_desk.review_queue import QUEUE_VERSION, build
        from integrated_desk.storage import put

        team = self.folder / 'team'
        quote = 'Customers renew annual subscription contracts.'
        matched = {'source_id': '10-K:L1', 'kind': 'line', 'quote': quote}
        mismatch = {**matched, 'quote': 'All customers renew their contracts.'}
        unknown = {**matched, 'source_id': '10-K:L2'}
        put(team / 'role_sources.json', {matched['source_id']: matched})
        examples = {'supported': [matched], 'partial': [matched, mismatch],
                    'reject': [mismatch], 'unresolved': [unknown]}
        put(team / 'claim_ledger.json', {'claims': [
            {'claim_id': key, 'part': 'Business', 'text': 'Insight: Contracts could support retention.',
             'evidence': evidence} for key, evidence in examples.items()]})
        manager = {'Business': []}
        put(team / 'review_final.json', manager)
        put(self.folder / 'inputs/desk_input.json', {'review_queue_version': QUEUE_VERSION})

        claims = {claim.claim_id: claim for claim in narrative_claims(self.folder, manager)}
        self.assertEqual(claims['supported'].claim_type, 'Analyst Judgment')
        self.assertEqual(claims['supported'].status, 'SUPPORTED')
        finding = next(item for item in build(self.folder, {})['items'] if item['id'] == 'narrative_evidence')
        self.assertEqual(finding['details']['claim_statuses'], {
            'partial': 'PARTIALLY_SUPPORTED', 'reject': 'REJECTED', 'unresolved': 'UNRESOLVED'})

    def test_verify_only_copies_sources_and_never_changes_original(self):
        self.run_flow()
        original={p.relative_to(self.folder).as_posix():p.read_bytes() for p in self.folder.rglob('*') if p.is_file()}
        with tempfile.TemporaryDirectory() as destination_parent:
            copied=copy_saved_run(self.folder,Path(destination_parent))
            provider=Provider(); calls=SingleCalls('fixture-key',copied,client=provider)
            with contextlib.redirect_stdout(io.StringIO()):
                VerificationFlow(calls).kickoff(inputs={'folder':str(copied)})
            batches=json.loads((copied/'verifier_output.json').read_text(encoding='utf-8'))['batches']
            self.assertEqual(calls.counts,{})
            self.assertEqual(len(provider.requests),0)
            self.assertTrue(all(row['cached_from'] for row in batches))
            self.assertFalse((copied/'research_analyst.json').exists())
            self.assertTrue((copied/'facts.json').exists())
            self.assertTrue((copied/'verified_report.md').exists())
            self.assertNotEqual(copied,self.folder)
        self.assertEqual(original,{p.relative_to(self.folder).as_posix():p.read_bytes() for p in self.folder.rglob('*') if p.is_file()})

    def test_unique_folders_never_reuse_an_earlier_directory(self):
        a,_=unique_folder('Fixture issuer',self.folder)
        b,_=unique_folder('Fixture issuer',self.folder)
        self.assertNotEqual(a,b)
        self.assertTrue(a.is_dir() and b.is_dir())

    def test_call_limit_is_checked_before_sdk_request(self):
        provider=Provider(); calls=SingleCalls('fixture-key',self.folder,client=provider)
        # Bound applies even when caller attempts to bypass graph services.
        calls.counts[RESEARCH]=2
        with self.assertRaises(RuntimeError): calls.call(RESEARCH,{}, {})
        self.assertFalse(provider.requests)

    def test_cli_has_no_skip_verifier_option(self):
        for flag in ('--data-only','--step','--no-verify','--skip-verifier'):
            with contextlib.redirect_stderr(io.StringIO()),self.assertRaises(SystemExit):
                desk_main(['TEST',flag])

    def test_quarterly_rejects_forecast_inputs_before_creating_a_run(self):
        from integrated_desk.pipeline import Desk
        from web_server import Jobs

        output = self.folder / 'runs'
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors), self.assertRaises(SystemExit) as result:
            desk_main(['TEST', '--mode', 'quarterly', '--forecast-assumptions', '-',
                       '--output', str(output)])
        self.assertEqual(result.exception.code, 2)
        self.assertIn('Choose annual reporting to use forecast assumptions.', errors.getvalue())
        for run in (Desk(output).execute, Jobs(output).launch):
            with self.subTest(entry_point=run.__qualname__):
                with self.assertRaisesRegex(ValueError, 'Choose annual reporting'):
                    run('TEST', mode='quarterly', forecast_assumptions={})
        self.assertFalse(output.exists())


if __name__=='__main__': unittest.main()
