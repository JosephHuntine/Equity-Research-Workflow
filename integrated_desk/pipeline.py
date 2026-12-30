"""Run live ticker research, valuation, and output validation."""
import contextlib,json,re,sys,time
from datetime import datetime
from pathlib import Path
from uuid import uuid4
from . import parts,worksheet
from .storage import SharedSEC,put,digest
from .hook import Hook
from .research_packet import PACKET_NAME, build as build_research_packet
from .publication_review import review as publication_review, render as render_publication_review
from .review_queue import QUEUE_VERSION, build as build_review_queue

PROJECT=Path(__file__).resolve().parents[1]
TICKER=re.compile(r'^[A-Z0-9][A-Z0-9.-]{0,14}$')
REPORTING_MODES = ('annual', 'quarterly')
DEFAULT_REPORTING_MODE = 'annual'

class PartFailure(RuntimeError):
 def __init__(self,part,error,folder):self.part,self.error,self.folder=part,str(error),Path(folder);super().__init__(part+': '+str(error))

class Tee:
 def __init__(self,*streams):self.streams=streams
 def write(self,text):
  for stream in self.streams:stream.write(text);stream.flush()
  return len(text)
 def flush(self):
  for stream in self.streams:stream.flush()

def compose(root):
 root=Path(root);ledger=json.loads((root/'filings_read.json').read_text(encoding='utf-8')) if (root/'filings_read.json').exists() else {}
 citations=[]
 for acc,row in sorted(ledger.items()):
  if row.get('documents'):
   citations.append(row['form']+' '+acc+' — '+row['documents'][0])
 first='Filings read: '+('; '.join(citations) or 'none')
 review='\n'.join(render_publication_review(publication_review(root)))
 evidence_report=root/'team/evidence_report.md'
 if evidence_report.exists():
  from .evidence_report import render
  body=evidence_report.read_text(encoding='utf-8')
  if body!=render(root):raise ValueError('Evidence report differs from the checked SEC facts')
 else:
  verified_path=root/'team/verified_report.md'
  if not verified_path.is_file():raise ValueError('Missing verified research report')
  _,_,body=verified_path.read_text(encoding='utf-8').partition('\n')
  if body.lstrip().startswith('| ID | Number | Mark | Correction | Real source / reason |'):
   _,_,body=body.lstrip().partition('\n\n')
 inputs=root/'inputs/desk_input.json'
 if inputs.is_file() and json.loads(inputs.read_bytes()).get('group_statement_highlights'):
  from .statement_highlights import grouped_highlights
  body=grouped_highlights(body)
 view=(root/'worksheet/worksheet.md').read_text(encoding='utf-8')
 return first+'\n\n'+review+'\n\n---\n\n'+body.strip()+'\n\n---\n\n'+view


class Desk:
 def __init__(self,output=None,*,backend=parts,forbidden=(),key='',ua='',clock=time.perf_counter):
  self.output=Path(output or PROJECT/'runs').resolve();self.backend=backend;self.key=key;self.ua=ua;self.clock=clock;self.forbidden=forbidden
  self.root=None;self.timings={};self.order=[]
 def redact(self,message):
  text=str(message)
  for value in self.forbidden:
   if value:text=text.replace(value,'[redacted]')
  return text
 def phase(self,name,operation):
  self.order.append(name);start=self.clock();error=None;result=None
  log=self.root/'logs'/f'{name}.log';log.parent.mkdir(exist_ok=True)
  with log.open('w',encoding='utf-8') as stream,contextlib.redirect_stdout(Tee(sys.stdout,stream)),contextlib.redirect_stderr(Tee(sys.stderr,stream)):
   try:result=operation()
   except Exception as exc:error=self.redact(exc);print(name+' failed: '+error,flush=True)
   elapsed=self.clock()-start;print(f'{name} elapsed seconds: {elapsed:.6f}',flush=True)
  self.timings[name]=elapsed;put(self.root/'timings.json',self.timings)
  try:
   self.hook.scan()
  except Exception as exc:error='output hook: '+self.redact(exc)
  if error:raise PartFailure(name,error,self.root)
  return result
 def team_join(self,operation):
  operation()
  # This saved completion artifact is the pipeline join. The worksheet is
  # launched only after it exists and consumes the verified team run it names.
  put(self.root/'team/worksheet_input.json',{'producer':'Analyst Guardrails',
      'verified_report':'evidence_report.md' if (self.root/'team/evidence_report.md').exists() else 'verified_report.md','facts':'facts.json',
      'rules':json.loads((self.root/'inputs/worksheet_rules.json').read_text(encoding='utf-8'))})
  return self.root/'team/worksheet_input.json'
 def finish(self,status):
  run_status = {'status': status, 'order': self.order, 'ticker': self.ticker,
                'client_view': 'withheld',
                'client_view_reason': 'The desk records automated checks only. Human review and sign-off are required before client release.',
                'client_recommendation_status':'withheld',
                'client_recommendation_reason':'Research checks or worksheet decision inputs remain unresolved.'}
  team_status_path=self.root/'team/run_status.json'
  team_status=json.loads(team_status_path.read_text(encoding='utf-8')) if team_status_path.is_file() else {}
  research_clear=(status=='completed' and team_status.get('status')=='passed'
                  and team_status.get('advisor',{}).get('manager_clear') is True
                  and team_status.get('advisor',{}).get('verifier_clear') is True)
  run_status['research_report_status']='passed_automated_checks_pending_human_review' if research_clear else 'needs_review'
  worksheet_path = self.root / 'worksheet/worksheet.json'
  if worksheet_path.is_file():
   data = json.loads(worksheet_path.read_text(encoding='utf-8'))
   blockers = worksheet.decision_blockers(data)
   queue = build_review_queue(self.root, data)
   review_blockers = {item['id']: item['message'] for item in queue['items'] if item['severity'] == 'blocker'}
   blockers.update(review_blockers)
   if review_blockers:
    run_status['research_report_status'] = 'needs_review'
   if not (self.root / 'inputs/closing_price.json').is_file():
    blockers['reference_close'] = 'A dated close receipt was not saved by this run.'
   run_status['decision_blockers'] = blockers
   run_status['client_recommendation_status']=(
    'eligible_for_human_review' if research_clear and not blockers else 'withheld')
   if not research_clear:
    run_status['client_recommendation_reason']='Manager or Verifier checks are not clear; see team/review_final.json and team/run_status.json.'
   elif blockers:
    run_status['client_recommendation_reason']='Valuation, data, or reconciliation blockers remain; see decision_blockers.'
   else:
    run_status['client_recommendation_reason']='All automated gates are clear; independent human sign-off is still required.'
  put(self.root/'status.json',run_status)
  put(self.root / PACKET_NAME, build_research_packet(self.root))
  self.hook.scan()
  files={p.relative_to(self.root).as_posix():digest(p) for p in self.root.rglob('*') if p.is_file() and '.desk_audit' not in p.relative_to(self.root).parts and p.name!='manifest.json'}
  put(self.root/'manifest.json',{'format':1,'ticker':self.ticker,'artifacts':files,'final_sha256':digest(self.root/'final_report.md'),'status':status})
  self.hook.scan();print('Run status: '+status,flush=True);print('Run folder: '+str(self.root.resolve()),flush=True);print('Final report: '+str((self.root/'final_report.md').resolve()),flush=True)
  return self.root
 def execute(self, ticker, *, mode=DEFAULT_REPORTING_MODE, price=None, price_cutoff=None, price_calendar=None,
             peers=(), financial_datasets_api_key='', lseg_app_key='', wrds_credentials=None, forecast_assumptions=None,
             valuation_policy=None, reviewed_instructions=None, peer_override=None):
  from closing_price import PriceDataError, read_us_close
  from . import market_history
  from .research_packet import load_object

  self.ticker = ticker.upper()
  if not TICKER.fullmatch(self.ticker):
   raise ValueError('Invalid ticker')
  if mode not in REPORTING_MODES:
   raise ValueError('Choose annual or quarterly reporting.')
  if mode != 'annual' and forecast_assumptions is not None:
   raise ValueError('Choose annual reporting to use forecast assumptions.')
  if peer_override is not None:
   from .peer_selection import parse_override
   if peers:
    raise ValueError('Choose either additional peer candidates or a peer override.')
   peer_override = parse_override(self.ticker, ' '.join(peer_override['tickers']), peer_override['rationale'])
  if reviewed_instructions is not None:
   from .assumption_chat import INPUT_FILE, approved_inputs
   if forecast_assumptions is not None or valuation_policy is not None:
    raise ValueError('Choose reviewed instructions or a structured assumption file for this run.')
   reviewed_instructions = approved_inputs(reviewed_instructions)
   if mode != 'annual' and reviewed_instructions['forecast_overrides']:
    raise ValueError('Choose annual reporting to use forecast assumptions.')
   valuation_policy = reviewed_instructions['valuation_weights'] or None
  started = datetime.now().astimezone()
  stamp = started.strftime('%Y-%m-%d_%H-%M-%S_%f%z') + '_' + uuid4().hex[:10]
  self.root = self.output / (self.ticker + '_' + stamp)
  self.root.mkdir(parents=True)
  self.order = []
  self.timings = {}
  self.hook = Hook(self.root, self.forbidden)
  self.shared = SharedSEC(self.root, user_agent=self.ua)

  def collect_inputs():
   if reviewed_instructions is not None:
    put(self.root / 'inputs' / INPUT_FILE, reviewed_instructions)
   if valuation_policy is not None:
    from .valuation_summary import POLICY_FILE, parse_policy
    put(self.root / 'inputs' / POLICY_FILE, parse_policy(valuation_policy))
   reference_price = price
   wrds = {}
   if wrds_credentials:
    from .wrds_market import collect as collect_wrds
    try:
     candidate_symbols = tuple(dict.fromkeys([*peers, *(peer_override or {}).get('tickers', [])]))
     wrds = collect_wrds(self.ticker, candidate_symbols, price_cutoff or started, price_calendar, *wrds_credentials)
    except Exception as error:
     wrds = {'blocker': f'WRDS market data unavailable ({type(error).__name__}).'}
    put(self.root / 'inputs/wrds_market.json', wrds)
    if receipt := wrds.get('receipts', {}).get(self.ticker):
     if price is None:
      put(self.root / 'inputs/closing_price.json', receipt)
      reference_price = float(receipt['close'])
   if financial_datasets_api_key or (lseg_app_key and not wrds_credentials):
    from .provider_sources import fetch_provider_inputs
    _, lseg_close = fetch_provider_inputs(
        self.root, self.ticker, fds_key=financial_datasets_api_key,
        lseg_app_key=lseg_app_key if not wrds_credentials else '',
        save_close_receipt=reference_price is None and price_cutoff is None)
    if reference_price is None and price_cutoff is None and lseg_close:
     reference_price = float(lseg_close['close'])
   if reference_price is None and not wrds_credentials:
    try:
     receipt = read_us_close(self.ticker, price_cutoff or started, calendar_name=price_calendar)
    except PriceDataError as error:
     print(f'Reference close unavailable: {self.redact(error)}', flush=True)
    else:
     put(self.root / 'inputs/closing_price.json', receipt)
     reference_price = float(receipt['close'])
   market_series = wrds.get('history')
   if not market_series:
    market_series = ({'blocker': wrds['blocker']} if wrds.get('blocker') else market_history.collect(
        self.ticker, load_object(self.root / 'inputs/closing_price.json')))
   put(self.root / 'inputs' / market_history.HISTORY_FILE, market_series)
   if reason := market_series.get('blocker'):
    print(f'Stock history unavailable: {reason}', flush=True)
   put(self.root / 'inputs/desk_input.json', {
       'ticker': self.ticker, 'started_at': started.isoformat(), 'mode': mode,
       'review_queue_version': QUEUE_VERSION,
       'extended_review': True,
       'price': reference_price, 'price_cutoff': (price_cutoff or started).isoformat(),
       'peers': list(peers), 'model_provider': 'gemini',
       **({'peer_override': peer_override} if peer_override else {}),
       'sec_source': 'live_edgar', 'include_checked_release': True,
       'include_revenue_period_comparison': True, 'show_provisional_report': True,
       'omit_unresolved_placeholders': True, 'include_dated_release_highlights': True,
       'group_statement_highlights': True,
   })
   rules = json.loads((PROJECT / 'config' / 'worksheet_rules.json').read_text(encoding='utf-8'))
   put(self.root / 'inputs/worksheet_rules.json', rules)
   if forecast_assumptions is not None:
    from .operating_model import parse_assumptions
    parse_assumptions(forecast_assumptions)
    put(self.root / 'inputs/forecast_assumptions.json', forecast_assumptions)
   return reference_price

  try:
   reference_price = self.phase('Inputs', collect_inputs)
   joined = self.phase('Analyst Guardrails', lambda: self.team_join(
       lambda: self.backend.team(self.root, self.shared, self.ticker, mode, reference_price, self.key)))
   def value():
    if forecast_assumptions is None:
     from .forecast_review import propose
     propose(self.root / 'team', self.key)
    worksheet.run(joined)
   self.phase('Valuation', value)
   self.phase('Report', lambda: (self.root / 'final_report.md').write_text(
       compose(self.root), encoding='utf-8', newline='\n'))
   status = 'completed_with_limitations' if (self.root / 'team/evidence_report.md').is_file() else 'completed'
   return self.finish(status)
  except Exception as exc:
   failure = exc if isinstance(exc, PartFailure) else PartFailure('Desk', self.redact(exc), self.root)
   put(self.root / 'status.json', {'status': 'failed', 'part': failure.part,
       'error': failure.error, 'client_view': 'withheld', 'order': self.order})
   raise failure
