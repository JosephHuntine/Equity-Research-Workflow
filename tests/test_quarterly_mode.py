"""Quarter-only filing identity, exact periods and annual-mode isolation; offline."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from copy import deepcopy
from integrated_desk.evidence.quarterly_mode import extract_quarterly_facts,quarter_sections
from equity_desk import calculate,extract_facts
from integrated_desk.evidence.desk_verifier import SavedEvidence as Evidence

ACC='0000000001-26-000003'
HTML='''<html><xbrli:context id="quarter"><xbrli:entity><xbrli:identifier>0000000001</xbrli:identifier></xbrli:entity><xbrli:period><xbrli:startDate>2026-07-05</xbrli:startDate><xbrli:endDate>2026-10-03</xbrli:endDate></xbrli:period></xbrli:context>
<xbrli:context id="prior"><xbrli:entity><xbrli:identifier>0000000001</xbrli:identifier></xbrli:entity><xbrli:period><xbrli:startDate>2025-06-29</xbrli:startDate><xbrli:endDate>2025-09-27</xbrli:endDate></xbrli:period></xbrli:context>
<xbrli:context id="ytd"><xbrli:entity><xbrli:identifier>0000000001</xbrli:identifier></xbrli:entity><xbrli:period><xbrli:startDate>2026-01-01</xbrli:startDate><xbrli:endDate>2026-10-03</xbrli:endDate></xbrli:period></xbrli:context>
<table><tr><td>Three Months Ended</td><td>Nine Months Ended</td></tr><tr><td><ix:nonFraction name="us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax" contextRef="quarter">120</ix:nonFraction></td><td><ix:nonFraction name="us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax" contextRef="ytd">350</ix:nonFraction></td></tr></table></html>'''

def fixture():
 def row(start,end,val,acc=ACC):return dict(start=start,end=end,val=val,form='10-Q',accn=acc,filed='2026-11-12',fy=2026,fp='Q3')
 return {'cik':1,'facts':{'us-gaap':{
  'RevenueFromContractWithCustomerExcludingAssessedTax':{'units':{'USD':[
   row('2026-07-05','2026-10-03',120),row('2025-06-29','2025-09-27',100),row('2026-01-01','2026-10-03',350),
   row('2026-07-05','2026-10-03',999,'other-accession')]}},
  'NetCashProvidedByUsedInOperatingActivities':{'units':{'USD':[row('2026-01-01','2026-10-03',90)]}},
  'EarningsPerShareDiluted':{'units':{'USD/shares':[row('2026-07-05','2026-10-03',2)]}}}}}

class QuarterlyModeTests(unittest.TestCase):
 def facts(self,raw=None,html=HTML):return extract_quarterly_facts(raw or fixture(),'0000000001',{'form':'10-Q','accessionNumber':ACC,'reportDate':'2026-10-03'},html)
 def test_selected_accession_and_exact_dates_keep_quarter_and_ytd_separate(self):
  f=self.facts();c=f['concepts']['revenue']
  self.assertEqual((f['mode'],f['current_period']['start'],f['current_period']['end']),('quarterly','2026-07-05','2026-10-03'))
  self.assertEqual(c['current']['val'],120);self.assertEqual(c['prior']['val'],100)
  self.assertEqual(c['ytd_current']['val'],350);self.assertEqual(c['current']['accn'],ACC)
  self.assertIsNone(f['concepts']['operating_cash_flow']['current'])
  self.assertEqual(f['concepts']['operating_cash_flow']['ytd_current']['val'],90)
 def test_combined_week_period_label_keeps_quarter_separate(self):
  html = HTML.replace('Three Months Ended', '12 and 28-week periods then ended')
  facts = self.facts(html=html)
  revenue = facts['concepts']['revenue']
  self.assertEqual(revenue['current']['val'], 120)
  self.assertEqual(revenue['prior']['val'], 100)
  self.assertEqual(revenue['ytd_current']['val'], 350)
  ambiguous = self.facts(html=html.replace('12 and 28-week', '28-week'))
  self.assertIsNone(ambiguous['concepts']['revenue']['current'])
 def test_unknown_tag_missing_context_and_conflicts_stay_unavailable(self):
  raw=fixture();rows=raw['facts']['us-gaap'].pop('RevenueFromContractWithCustomerExcludingAssessedTax')
  raw['facts']['us-gaap']['UnrecognizedRevenue']=rows
  self.assertIsNone(self.facts(raw)['concepts']['revenue']['current'])
  self.assertIsNone(self.facts(html='<html>No XBRL contexts</html>')['concepts']['revenue']['current'])
  raw=fixture();raw['facts']['us-gaap']['RevenueFromContractWithCustomerExcludingAssessedTax']['units']['USD'].append(dict(raw['facts']['us-gaap']['RevenueFromContractWithCustomerExcludingAssessedTax']['units']['USD'][0],val=121))
  self.assertIsNone(self.facts(raw)['concepts']['revenue']['current'])
 def test_no_annualized_pe_roe_or_ytd_cashflow_as_quarter(self):
  f=self.facts();results=calculate(f,60)
  self.assertIsNone(results['price_to_earnings']['value']);self.assertIsNone(results['return_on_average_equity_pct']['value'])
  self.assertIsNone(results['free_cash_flow_USD']['value']);self.assertAlmostEqual(results['revenue_growth_pct']['value'],20)
  with self.assertRaisesRegex(ValueError,'No supported annual'):extract_facts(fixture(),'0000000001')
 def test_verifier_rejects_wrong_accession_and_period_including_ytd(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);(p/'facts.json').write_text(json.dumps(self.facts()), encoding='utf-8');e=Evidence(p)
   s={'kind':'tag','entity':'subject','tag':'us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax','filing':ACC,'period_start':'2026-07-05','period_end':'2026-10-03','unit':'USD'}
   self.assertEqual(e.check_source(120,s)[0],'correct')
   self.assertEqual(e.check_source(120,dict(s,filing='other'))[0],'unsupported')
   self.assertEqual(e.check_source(120,dict(s,period_start='2026-01-01'))[0],'wrong')
   self.assertEqual(e.check_source(350,dict(s,period_start='2026-01-01'))[0],'correct')
 def test_real_quarter_sections_no_annual_business_substitute(self):
  text='Item 1. Financial Statements\nStatements.\nNote 1. Description of the Business and Basis of Presentation\nThe issuer distributes equipment.\nNote 2. Revenue\nNumbers.\nItem 2. Management Discussion\nDemand softened.\nItem 3. Market Risk\nRisk.'
  business,mda=quarter_sections(text)
  self.assertTrue(any('distributes equipment' in text.splitlines()[i] for i in business))
  self.assertEqual([text.splitlines()[i] for i in mda],['Item 2. Management Discussion','Demand softened.'])
  self.assertEqual(quarter_sections('Quarter report without identified sections'),([],[]))
