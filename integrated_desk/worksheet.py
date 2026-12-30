"""Pipeline consumer: read saved team files only. No network, model, or SEC client."""
import json
from decimal import Decimal
from pathlib import Path
from . import enterprise_comps, operating_model, valuation_summary
from .storage import put

def compute(team,rules):
 team=Path(team);facts=json.loads((team/'facts.json').read_text(encoding='utf-8'));mode=facts.get('mode','annual')
 def saved(path):
  return json.loads(path.read_bytes()) if path.is_file() else {}
 result={'mode':mode,'period':facts['current_period'],
         'rules':rules,'inputs':{},'calculations':{},'unavailable':{},'sources':{}}
 def take(name,concept):
  row=facts.get('concepts',{}).get(concept,{}).get('current')
  if row and row.get('unit')=='USD':
   result['inputs'][name]=str(row['val']);result['sources'][name]={'file':'team/facts.json','tag':row['tag'],'accession':row['accn'],'start':row.get('start'),'end':row['end'],'unit':row['unit']}
   return row
  result['unavailable'][name]='No exact saved USD fact for the selected reporting period.'
 net=take('after_tax_earnings','net_income');capex=take('capital_spending','capex')
 if mode=='annual' and net and capex:
  raw=json.loads((team/'companyfacts_raw.json').read_text(encoding='utf-8')) if (team/'companyfacts_raw.json').exists() else {}
  dep=None
  for tag in ('Depreciation',):
   rows=[r for r in raw.get('facts',{}).get('us-gaap',{}).get(tag,{}).get('units',{}).get('USD',[])
         if r.get('accn')==net['accn'] and r.get('start')==net.get('start') and r.get('end')==net['end'] and r.get('form') in ('10-K','10-K/A')]
   if len({r['val'] for r in rows})==1:
    dep=rows[0];result['inputs']['depreciation']=str(dep['val']);result['sources']['depreciation']={'file':'team/companyfacts_raw.json','tag':'us-gaap:'+tag,'accession':dep['accn'],'start':dep['start'],'end':dep['end'],'unit':'USD'};break
  if dep is None:result['unavailable']['depreciation']='No allowlisted depreciation fact with the same accession and exact annual period.'
  if dep and Decimal(str(capex['val']))>=0:
   a,b,c=[Decimal(str(r['val'])) for r in (net,dep,capex)];owner=a+b-c
   result['calculations']['owner_cash_flow']={'value':str(owner),'unit':'USD','arithmetic':f'{a} + {b} - {c} = {owner}','inputs':['after_tax_earnings','depreciation','capital_spending']}
   if owner>0:
    for key in ('low','mid'):
     rate=Decimal(rules[key+'_rate'])
     if not 0<rate<1:raise ValueError('Worksheet capitalization rates must be between zero and one')
     result['calculations'][key+'_cash_flow_capitalization']={'value':str(owner/rate),'unit':'USD','arithmetic':f'{owner} / {rate} = {owner/rate}','inputs':['owner_cash_flow',key+'_rate']}
   else:result['unavailable']['value_cases']='Owner cash flow is not positive; no positive value case is established.'
 else:result['unavailable']['owner_cash_flow']='Annual owner cash flow and value cases are unavailable in quarterly mode or when the matched annual operands are missing. No annualization.'
 close = None
 close_file = team.parent / 'inputs/closing_price.json'
 if close_file.is_file():
  close = json.loads(close_file.read_bytes())
  result['inputs']['reference_close_USD_per_share'] = str(close['close'])
  result['sources']['reference_close_USD_per_share'] = {
      'kind': 'market_close', 'file': 'inputs/closing_price.json', 'unit': 'USD/share',
      'date': close.get('trading_date') or close.get('date'), 'provider': close['source']}
 else:
  aux_file = team / 'verification_facts.json'
  price = json.loads(aux_file.read_bytes()).get('user_price') if aux_file.is_file() else None
  if price is not None:
   value = Decimal(str(price))
   if value.is_finite() and value > 0:
    result['inputs']['user_price_USD_per_share'] = str(value)
    result['sources']['user_price_USD_per_share'] = {
        'kind': 'user_input', 'file': 'team/verification_facts.json', 'unit': 'USD/share'}
 result['limitations']='Cash-flow capitalization estimates operating value. The per-share scenarios use diluted earnings.'
 if 'decision_valuation' in rules:
  from . import valuation
  growth_evidence={}
  if rules['decision_valuation'].get('growth_method')=='annual_ytd_industry':
   raw=saved(team/'companyfacts_raw.json')
   growth_evidence['earlier']=valuation.earlier_annual_sales_growth(facts,raw)
   filings=saved(team/'selected_filings.json')
   selection=filings.get('10-Q')
   html=team/'10-Q.html'
   if raw and selection and html.is_file():
    from integrated_desk.evidence.quarterly_mode import extract_quarterly_facts
    quarterly=extract_quarterly_facts(raw,facts['cik'],selection,html.read_bytes())
    growth_evidence['ytd']=valuation.ytd_sales_growth(quarterly)
  peer_facts = saved(team/'peers.json')
  peer_closes = saved(team.parent/'inputs/peer_closes.json')
  result['decision_valuations']=valuation.compute(
   facts,rules['decision_valuation'],peer_facts,peer_closes,**growth_evidence)
  result['enterprise_comparables'] = enterprise_comps.compute(
   team, facts, peer_facts, peer_closes, saved(team.parent/'inputs/peer_selection.json'), close)
 assumptions_file = team.parent / 'inputs/forecast_assumptions.json'
 from .forecast_review import REVIEW_FILE, inputs_from_review
 review_file = team / REVIEW_FILE
 forecast_review = json.loads(review_file.read_bytes()) if review_file.is_file() else {}
 if assumptions_file.is_file():
  config = json.loads(assumptions_file.read_bytes())
  raw = saved(team / 'companyfacts_raw.json') if isinstance(config, dict) and 'financing' in config else None
 else:
  raw = saved(team / 'companyfacts_raw.json')
  config = inputs_from_review(team, facts, raw)
 from .assumption_chat import INPUT_FILE, merge_forecast
 instruction_file = team.parent / 'inputs' / INPUT_FILE
 overrides = json.loads(instruction_file.read_bytes()).get('forecast_overrides', {}) if instruction_file.is_file() else {}
 if overrides and config is not None:
  try:
   config = merge_forecast(config, overrides)
  except ValueError as error:
   config = None
   forecast_review = {'status': 'blocked', 'reason': f'Analyst forecast edits require review. {error}'}
 result['operating_model'] = operating_model.compute(facts, config, close, raw=raw)
 if assumptions_file.is_file():
  result['operating_model']['assumption_basis'] = 'Analyst-provided inputs'
 elif config is not None and overrides:
  result['operating_model']['assumption_basis'] = 'Analyst overrides on SEC-backed forecast inputs'
 elif config is not None:
  result['operating_model']['assumption_basis'] = 'Forecast Analyst estimates checked by Analyst Guardrails'
 if forecast_review.get('status') == 'blocked':
  result['operating_model']['blocker'] = forecast_review['reason']
 policy_file = team.parent / 'inputs' / valuation_summary.POLICY_FILE
 policy = json.loads(policy_file.read_bytes()) if policy_file.is_file() else None
 result['valuation_summary'] = valuation_summary.compute(result, policy, close)
 return result

def decision_blockers(data):
    """A supported valuation method is required for a reference-price comparison."""
    methods = data.get('decision_valuations', {})
    model = data.get('operating_model', {})
    base_dcf = model.get('scenarios', {}).get('base', {}).get('dcf', {})
    if 'implied_price' in base_dcf or any('base' in method for method in methods.values()):
        return {}
    return {'per_share_value': methods.get('pro_forma', {}).get(
        'reason', 'A supported per-share valuation is unavailable.')}


def render(data):
 lines=['## Worksheet','',f"Reporting mode: {data['mode']}. Quarter and year-to-date amounts are not annual amounts.",'',
        '### Filing inputs','']
 for name,value in data['inputs'].items():
  s=data['sources'][name]
  if s.get('kind')=='user_input':lines.append(f"- {name}: {value} {s['unit']} [source: {s['file']}; user input, not an SEC fact or market close]")
  elif s.get('kind')=='market_close':lines.append(f"- {name}: {value} {s['unit']} [source: {s['provider']}; close date: {s['date']}; {s['file']}]")
  else:lines.append(f"- {name}: {value} {s['unit']} [source: {s['file']}; {s['tag']}; accession={s['accession']}; start={s.get('start')}; end={s['end']}]")
 lines+=['','### Calculated metrics','']
 for name,row in data['calculations'].items():lines.append(f"- {name}: {Decimal(row['value']):,.2f} {row['unit']}")
 lines+=['','### Unavailable inputs','']+[f'- {name}: unavailable — {reason}' for name,reason in data['unavailable'].items()]
 lines+=['',data['limitations']]
 if 'decision_valuations' in data:
  from .valuation import render
  lines+=['',*render(data['decision_valuations'])]
 if 'enterprise_comparables' in data:
  lines+=['',*enterprise_comps.render(data['enterprise_comparables'])]
 if 'operating_model' in data:
  lines+=['',*operating_model.render(data['operating_model'])]
 if 'valuation_summary' in data:
  lines+=['',*valuation_summary.render(data['valuation_summary'])]
 return '\n'.join(lines)+'\n'

def run(saved_team_output):
 saved_team_output=Path(saved_team_output).resolve()
 if saved_team_output.name!='worksheet_input.json' or saved_team_output.parent.name!='team':raise ValueError('Worksheet requires the completed team pipeline output')
 root=saved_team_output.parent.parent;join=json.loads(saved_team_output.read_text(encoding='utf-8'))
 report=join['verified_report']
 if join['facts']!='facts.json' or report not in ('verified_report.md','evidence_report.md') or not (saved_team_output.parent/report).is_file():raise ValueError('Invalid team worksheet join')
 data=compute(root/'team',join['rules']);folder=root/'worksheet';folder.mkdir(exist_ok=True)
 put(folder/'worksheet.json',data);(folder/'worksheet.md').write_text(render(data),encoding='utf-8',newline='\n');return data
