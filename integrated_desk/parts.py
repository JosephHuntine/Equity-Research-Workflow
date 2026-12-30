"""Connect live SEC evidence to Analyst Guardrails and comparable valuation."""
import json
from pathlib import Path

from .storage import TeamSEC, put
from .peer_selection import SavedMarket, select_peers
from .research_packet import load_object


def record_team_filings(shared,folder):
 folder=Path(folder)
 aux=json.loads((folder/'verification_facts.json').read_text(encoding='utf-8')) if (folder/'verification_facts.json').exists() else {}
 facts=json.loads((folder/'facts.json').read_text(encoding='utf-8'));cik=facts['cik']
 for document,acc in aux.get('documents',{}).items():
  if (folder/(document+'.txt')).exists():
   url=f'https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace("-","")}/{acc}-index.html'
   form='8-K' if document=='earnings_release_99_1' else next((f for f in ('10-K','10-Q','8-K') if document.startswith(f)),document)
   shared.filing(acc,form,cik,'team',url)
 for concept in facts.get('concepts',{}).values():
  for key in facts.get('period_keys',('current','prior')):
   row=concept.get(key)
   if row:shared.filing(row['accn'],row.get('form'),cik,'saved XBRL facts',row.get('filing_url'))

def team(root,shared,ticker,mode,price,key):
 from equity_desk import DATA,Desk,resolve,filing_history,select_filings
 folder=Path(root)/'team';folder.mkdir(exist_ok=True);client=TeamSEC(shared)
 directory=client.json('https://www.sec.gov/files/company_tickers.json')
 identity=resolve(directory,ticker)
 cik=identity['cik']
 rows=filing_history(client,cik)
 selected=select_filings(client,cik,rows,mode)
 run_input=json.loads((Path(root)/'inputs/desk_input.json').read_text(encoding='utf-8'))
 wrds=load_object(Path(root)/'inputs/wrds_market.json')
 market=SavedMarket(wrds) if wrds else None
 peers=select_peers(Path(root),client,directory,identity,run_input.get('peers',[]),run_input['price_cutoff'],
                    override=run_input.get('peer_override'),
                    **({'market': market, 'close_reader': market.close} if market else {}))
 for filing in selected.values():
  client.get(filing['primary_url'])
 exhibit=selected.get('8-K', {}).get('release_url')
 if exhibit:client.get(exhibit)
 client.json(f'{DATA}/api/xbrl/companyfacts/CIK{cik}.json')
 if not key or key=='paste-here':
  from integrated_desk.agents.model_api import GEMINI_KEY_ERROR
  raise ValueError(GEMINI_KEY_ERROR)
 from integrated_desk.agents.analyst_guardrails import Runtime,EquityTeamFlow
 from integrated_desk.agents.team_runtime import SingleCalls
 def factory(args):
  args.check_draft_numbers=True
  desk=Desk(client,args);desk._folder=folder;desk._company=identity
  desk.stamp=json.loads((Path(root)/'inputs/desk_input.json').read_text(encoding='utf-8'))['started_at']
  put(folder/'company.json',identity);put(folder/'run.json',{'ticker':ticker,'mode':mode,'run_time':desk.stamp,'price_USD':price,'peers':peers})
  return desk
 flow=EquityTeamFlow(Runtime(key,client,desk_factory=factory,
                             calls_factory=lambda path: SingleCalls(key,path)))
 flow.kickoff(inputs={'ticker':ticker,'mode':mode,'price':price,'peers':peers})
 status=flow.state.outputs['Run Status'];record_team_filings(shared,folder)
 complete_team_report(root,status)

def complete_team_report(root,status):
 folder=Path(root)/'team'
 if status['status']!='passed':
  message='Analyst Guardrails '+status['status']+': '+('; '.join(status.get('errors',[])) or 'Manager or Verifier findings remain; see team/run_status.json')
  if not (folder/'verifier_output.json').is_file():
   raise ValueError(message)
  from .evidence_report import render
  try:
   report=render(root)
  except (ValueError, OSError, KeyError) as error:
   raise ValueError(f'{message}. Evidence summary unavailable: {error}') from error
  (folder/'evidence_report.md').write_text(report,encoding='utf-8')
  print('Research draft requires review. Writing the report with review findings.',flush=True)
