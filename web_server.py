"""Browser workspace connected to the desk.py command."""
import argparse,hashlib,json,os,re,subprocess,sys,threading
from collections import deque
from http.cookies import CookieError, SimpleCookie
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from uuid import uuid4
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from urllib.parse import urlparse
from integrated_desk import assumption_chat, publication
from integrated_desk.operating_model import parse_assumptions
from integrated_desk.pipeline import DEFAULT_REPORTING_MODE, REPORTING_MODES, PROJECT, TICKER
from integrated_desk.research_packet import PACKET_NAME
from integrated_desk.storage import digest
from integrated_desk.thesis_tracking import review_options
from integrated_desk.valuation import annual_sales_growth
from integrated_desk.valuation_summary import parse_policy
from integrated_desk.agents.model_api import GEMINI_KEY_NAMES
from integrated_desk.agents.report_chat import ChatUnavailable, answer_question, validate_conversation

class ReviewConflict(ValueError):
 pass


class RunBusy(ValueError):
 pass


class VisitorSession:
 def __init__(self,env_file):
  self.directory=TemporaryDirectory(prefix='desk-visitor-')
  self.jobs=Jobs(self.directory.name,env_file,limit_active=True)
  self.last_used=monotonic()
  self.requests=0
  self.runs=0
  self.publications=0


class PublicDesk:
 cookie_name='__Host-desk'

 def __init__(self,env_file,daily_runs,daily_chats):
  self.env_file=env_file
  self.limits={'runs':daily_runs,'chats':daily_chats}
  self.usage={name:deque() for name in self.limits}
  self.lock=threading.Lock()
  self.sessions={}
  self.chat_slots=threading.BoundedSemaphore(2)

 def lookup(self,identifier,*,create=False):
  with self.lock:
   now=monotonic()
   expired=[key for key,session in self.sessions.items()
            if not session.requests and not session.jobs.running() and now-session.last_used>=3600]
   for key in expired:
    self.sessions.pop(key).directory.cleanup()
   session=self.sessions.get(identifier)
   new_cookie=None
   if session is None:
    if not create:
     raise KeyError('No report is open in this browser session. Start a ticker run.')
    if len(self.sessions)>=64:
     raise RunBusy('The public desk is full. Try again later.')
    identifier=uuid4().hex
    session=self.sessions[identifier]=VisitorSession(self.env_file)
    new_cookie=f'{self.cookie_name}={identifier}; Path=/; Secure; HttpOnly; SameSite=Strict'
   session.requests+=1
   return session,new_cookie

 def release(self,session,*,discard=False):
  with self.lock:
   session.requests-=1
   session.last_used=monotonic()
   if discard and not session.requests and not session.jobs.running():
    key=next(key for key,item in self.sessions.items() if item is session)
    self.sessions.pop(key).directory.cleanup()

 def check_budget(self,kind):
  now=monotonic()
  usage=self.usage[kind]
  while usage and usage[0]<=now-86400:
   usage.popleft()
  if len(usage)>=self.limits[kind]:
   raise RunBusy('The public desk has reached its daily limit. Try again later.')
  return now

 def launch(self,session,*args):
  with self.lock:
   if any(item.jobs.running() for item in self.sessions.values()):
    raise RunBusy('A public research run is in progress. Try again in a few minutes.')
   if session.runs>=2:
    raise RunBusy('This browser session has used its two research runs.')
   now=self.check_budget('runs')
   identifier=session.jobs.launch(*args)
   self.usage['runs'].append(now)
   session.runs+=1
   return identifier

 def chat(self,operation,*args):
  if not self.chat_slots.acquire(blocking=False):
   raise RunBusy('The public AI assistants are busy. Try again shortly.')
  try:
   with self.lock:
    now=self.check_budget('chats')
    self.usage['chats'].append(now)
   return operation(*args)
  finally:
   self.chat_slots.release()

 def publish(self,session,identifier,data):
  with self.lock:
   if session.publications>=10:
    raise RunBusy('This browser session has reached its publication limit.')
   session.publications+=1
  try:
   return session.jobs.update_review(identifier,data)
  except Exception:
   with self.lock:
    session.publications-=1
   raise


class Jobs:
 def __init__(self,output,env_file=None,*,limit_active=False):
  self.output=Path(output).resolve()
  self.env_file=Path(env_file).expanduser().resolve() if env_file is not None else None
  self.jobs={}
  self.assumption_drafts={}
  self.lock=threading.Lock()
  self.review_lock=threading.Lock()
  self.limit_active=limit_active
 def draft_assumptions(self,ticker,message,previous=None,report_id=None,*,forecast_edits=None,weights=None):
  if not isinstance(ticker,str) or not TICKER.fullmatch(ticker.strip().upper()):
   raise ValueError('Enter a ticker before editing research assumptions.')
  ticker=ticker.strip().upper()
  plan=self.assumption_plan(previous,ticker) if previous is not None else assumption_chat.empty_plan()
  if forecast_edits is not None or weights is not None:
   if message is not None:
    raise ValueError('Choose direct edits or a chat instruction.')
   if previous is None and weights is None and report_id is not None:
    try:
     packet,_=publication.sealed_packet(self.completed_folder(report_id))
    except (KeyError,ValueError,OSError):
     packet=None
    if packet and packet['company_profile']['ticker']==ticker:
     methods=(packet['valuation'].get('summary') or {}).get('methods',{})
     weights={key:{'weight_pct': row['weight_pct'], 'rationale': row['rationale']}
              for key,row in methods.items() if row.get('rationale')}
   plan=assumption_chat.direct_edit(plan,forecast_edits,weights)
   reply,warning='Direct edits are ready to review.',None
  else:
   if not isinstance(message,str) or not 0<len(message.strip())<=assumption_chat.MAX_MESSAGE_LENGTH:
    raise ValueError('Enter an instruction of up to 2000 characters.')
   plan,reply,warning=assumption_chat.interpret(message.strip(),plan,self.env_file or PROJECT/'.env')
  preview=uuid4().hex
  with self.lock:
   self.assumption_drafts[preview]=(ticker,plan)
   if len(self.assumption_drafts)>64:
    del self.assumption_drafts[next(iter(self.assumption_drafts))]
  valuation=None
  if report_id is not None and not warning:
   try:
    folder=self.completed_folder(report_id)
    packet,_=publication.sealed_packet(folder)
    if packet['company_profile']['ticker']!=ticker:
     raise ValueError('The saved report belongs to a different ticker.')
    previous=None
    relative='inputs/'+assumption_chat.INPUT_FILE
    manifest=json.loads((folder/'manifest.json').read_bytes())
    if expected:=manifest['artifacts'].get(relative):
     saved=(folder/relative).read_bytes()
     if hashlib.sha256(saved).hexdigest()!=expected:
      raise ValueError('The previous assumption edits do not match this run.')
     previous=json.loads(saved).get('forecast_overrides')
    valuation=assumption_chat.preview_valuation(packet,plan,previous)
   except (KeyError,ValueError,OSError):
    valuation={'blocker':f'Open a completed research packet for {ticker} to preview the valuation.'}
  return {'id':preview,'ticker':ticker,'reply':reply,'warning':warning,'forecast_overrides':plan['forecast_overrides'],
          'valuation_weights':plan['valuation_weights'],'valuation_preview':valuation}

 def assumption_plan(self,identifier,ticker):
  with self.lock:
   if not isinstance(identifier,str) or identifier not in self.assumption_drafts:
    raise ValueError('The assumptions chat draft expired. Start a new assumptions chat.')
   draft_ticker,plan=self.assumption_drafts[identifier]
   if draft_ticker!=ticker:
    raise ValueError(f'This assumptions draft is for {draft_ticker}. Start a new draft for {ticker}.')
   return plan

 def launch(self,target,mode=DEFAULT_REPORTING_MODE,price=None,peers='',forecast_assumptions=None,valuation_policy=None,
            assumption_draft=None,peer_override=None,peer_rationale=None):
  if not TICKER.fullmatch(target.upper()):raise ValueError('Enter a ticker symbol')
  if mode not in REPORTING_MODES:raise ValueError('Choose annual or quarterly reporting.')
  if not isinstance(peers,str):raise ValueError('Enter peer symbols separated by spaces or commas')
  peers=list(dict.fromkeys(peers.upper().replace(',',' ').split()))
  if any(not TICKER.fullmatch(symbol) or symbol==target.upper() for symbol in peers):
   raise ValueError('Use valid peer symbols distinct from the subject in a single-ticker run')
  override=None
  if peer_override is not None or peer_rationale is not None:
   from integrated_desk.peer_selection import parse_override
   if peers:
    raise ValueError('Choose either additional peer candidates or a peer override.')
   override=parse_override(target,peer_override,peer_rationale)
  if price is not None:
   import math
   price=float(price)
   if not math.isfinite(price) or price<=0:raise ValueError('Price must be positive and finite')
  if forecast_assumptions is not None:
   if mode == 'quarterly':
    raise ValueError('Choose annual reporting to use forecast assumptions.')
   parse_assumptions(forecast_assumptions)
  if valuation_policy is not None:valuation_policy=parse_policy(valuation_policy)
  reviewed=None
  if assumption_draft is not None:
   if forecast_assumptions is not None or valuation_policy is not None:
    raise ValueError('Choose the assumptions chat or structured research inputs.')
   reviewed=assumption_chat.approved_inputs(self.assumption_plan(assumption_draft,target.upper()))
   if mode!='annual' and reviewed['forecast_overrides']:
    raise ValueError('Choose annual reporting to use forecast assumptions.')
  identifier=uuid4().hex;job={'id':identifier,'status':'running','lines':[],'folder':None,'error':None}
  with self.lock:
   if self.limit_active and any(item['status']=='running' for item in self.jobs.values()):
    raise RunBusy('A research run is already in progress for this account.')
   self.jobs[identifier]=job
  argv=[sys.executable,'-X','utf8','-u','-B',(PROJECT/'desk.py').as_posix(),target,'--mode',mode,'--output',str(self.output)]
  if price is not None:argv+=['--price',str(price)]
  if peers:argv+=['--peers',*peers]
  if override:argv+=['--peer-override',*override['tickers'],'--peer-rationale='+override['rationale']]
  if self.env_file is not None:argv+=['--env-file',str(self.env_file)]
  if forecast_assumptions is not None:argv+=['--forecast-assumptions','-']
  def work():
   try:
    with TemporaryDirectory(prefix='desk-run-inputs-') as directory:
     if reviewed is not None:
      instructions=Path(directory)/assumption_chat.INPUT_FILE
      instructions.write_text(publication.json_text(reviewed),encoding='utf-8')
      argv.extend(['--reviewed-instructions',str(instructions)])
     if valuation_policy is not None:
      policy_file=Path(directory)/'valuation_policy.json'
      policy_file.write_text(publication.json_text(valuation_policy),encoding='utf-8')
      argv.extend(['--valuation-policy',str(policy_file)])
     run_process()
   except Exception as exc:
    with self.lock:job.update(status='failed',error=str(exc))
  def run_process():
    env={**os.environ,'PYTHONUTF8':'1','PYTHONIOENCODING':'utf-8'}
    process=subprocess.Popen(argv,cwd=PROJECT,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                             stdin=subprocess.PIPE if forecast_assumptions is not None else subprocess.DEVNULL,
                             encoding='utf-8',shell=False,env=env)
    if process.stdin is not None:
     with process.stdin as assumptions_stream:
      json.dump(forecast_assumptions, assumptions_stream)
    for line in process.stdout:
     line=line.rstrip()
     with self.lock:
      job['lines'].append(line);job['lines']=job['lines'][-80:]
      for prefix in ('Run folder: ','Run folder kept: '):
       if line.startswith(prefix):
        folder=Path(line[len(prefix):]).resolve()
        if folder.is_relative_to(self.output):job['folder']=str(folder)
    code=process.wait()
    with self.lock:
     job['status']='completed' if code==0 else 'failed'
     if code:job['error']=next((x for x in reversed(job['lines']) if 'failed:' in x or ': error:' in x),'Desk command failed')
  threading.Thread(target=work,daemon=True).start();return identifier
 def get(self,identifier):
  with self.lock:
   if identifier not in self.jobs:raise KeyError(identifier)
   return dict(self.jobs[identifier])
 def running(self):
  with self.lock:
   return any(job['status']=='running' for job in self.jobs.values())
 def report(self,identifier):
  job=self.get(identifier)
  if job['status']!='completed' or not job['folder']:raise ValueError('Final report is not available')
  path=(Path(job['folder'])/'final_report.md').resolve()
  if not path.is_relative_to(self.output):raise ValueError('Report escapes output directory')
  status = self.summary(Path(job['folder']))
  if status is None:raise ValueError('Final report did not pass the saved report integrity check')
  return path.read_text(encoding='utf-8')
 def completed_folder(self,identifier):
  job = self.get(identifier)
  if job['status'] != 'completed' or not job['folder']:
   raise ValueError('Research packet is unavailable')
  folder = Path(job['folder']).resolve()
  path = (folder / PACKET_NAME).resolve()
  if not folder.is_relative_to(self.output) or path.parent != folder:
   raise ValueError('Research packet escapes the run directory')
  return folder
 def packet(self,identifier):
  folder=self.completed_folder(identifier)
  path=folder/PACKET_NAME
  manifest = json.loads((folder / 'manifest.json').read_bytes())
  data = path.read_bytes()
  if hashlib.sha256(data).hexdigest() != manifest.get('artifacts', {}).get(PACKET_NAME):
   raise ValueError('Research packet did not pass the saved artifact integrity check')
  return data.decode('utf-8')

 def review(self,identifier):
  folder=self.completed_folder(identifier)
  packet,fingerprint=publication.sealed_packet(folder)
  published=[]
  for directory in (folder/'publication').glob('*'):
   if not re.fullmatch(r'[0-9a-f]{64}',directory.name):continue
   try:
    decision,_=publication.published_artifact(folder,directory.name,fingerprint)
    timestamp=directory.stat().st_mtime_ns
   except (ValueError,OSError):
    continue
   published.append((timestamp,{'revision':directory.name,'approved_on':decision['approved_on'],
                                'rating':decision['rating'],'target_price_usd':decision['target_price_usd']}))
  publications=[item for _,item in sorted(published,key=lambda pair:pair[0],reverse=True)]
  with self.review_lock:
   try:
    decision,revision=publication.read_signoff(folder,packet,fingerprint)
    if revision is None and publications:
     decision,_=publication.published_artifact(folder,publications[0]['revision'],fingerprint)
    review_error=None
   except ValueError as exc:
    decision,revision=None,None
    review_error='The saved analyst sign-off needs attention. '+str(exc)
  return {'packet':packet,'decision':decision,'revision':revision,'review_error':review_error,
          'tracking_options':review_options(packet),
          'blockers':list(publication.blockers(packet)),'published':publications}

 def update_review(self,identifier,data):
  folder=self.completed_folder(identifier)
  action=data.get('action')
  if action not in ('preview','save','publish') or 'revision' not in data:
   raise ValueError('Choose whether to preview, save a draft, or approve the report.')
  with self.review_lock:
   packet,fingerprint=publication.sealed_packet(folder)
   if action=='preview':
    return {'preview_html':publication.preview(packet,fingerprint,data.get('decision'))}
   _,revision=publication.read_signoff(folder,packet,fingerprint)
   if data['revision']!=revision:
    raise ReviewConflict('A more recent sign-off draft was saved. Reload the review before continuing.')
   if action=='save':
    revision=publication.save_review_draft(folder,packet,fingerprint,data.get('decision'))
    return {'revision':revision}
   decision=publication.validate_decision(data.get('decision'),packet,fingerprint)
   report=publication.publish(folder,decision)
   return {'publication':report.parent.name,'approved_on':decision['approved_on'],
           'rating':decision['rating'],'target_price_usd':decision['target_price_usd']}

 def published_report(self,identifier,revision):
  folder=self.completed_folder(identifier)
  _,fingerprint=publication.sealed_packet(folder)
  _,html=publication.published_artifact(folder,revision,fingerprint)
  return html

 def summary(self,folder):
  manifest=folder/'manifest.json';report=folder/'final_report.md'
  try:
   saved=json.loads(manifest.read_text(encoding='utf-8'))
   if saved.get('status') not in ('completed','completed_with_limitations') or digest(report)!=saved.get('final_sha256'):
    return None
   result={'status':saved['status'],'ticker':saved.get('ticker'),'decision_blockers':{},
           'research_packet_available': PACKET_NAME in saved.get('artifacts', {})}
   status=folder/'status.json'
   expected=saved.get('artifacts',{}).get('status.json')
   if expected and status.is_file() and digest(status)==expected:
    data=json.loads(status.read_text(encoding='utf-8'))
    result['decision_blockers']=data.get('decision_blockers',{})
    result['client_view']=data.get('client_view')
   def sealed(name):
    path=folder/name
    expected=saved.get('artifacts',{}).get(name)
    if expected and path.is_file() and digest(path)==expected:
     return json.loads(path.read_text(encoding='utf-8'))
    return {}
   worksheet=sealed('worksheet/worksheet.json')
   records=sealed('team/quarterly_facts.json')
   team_status=sealed('team/run_status.json')
   growth=records.get('ratio:subject:quarter_revenue_growth_pct',{}).get('value')
   if growth is not None:
    result['revenue_growth']=dict(percent=growth, period='Quarter')
   elif observation:=annual_sales_growth(sealed('team/facts.json'), 'Fiscal year'):
    result['revenue_growth']=dict(percent=float(observation['growth'])*100, period='Fiscal year')
   count=team_status.get('number_count')
   unresolved=team_status.get('unresolved_numbers')
   if type(count) is int and type(unresolved) is int and 0<=unresolved<=count:
    result.update(number_count=count,verified_count=count-unresolved)
   result['valuations']=worksheet.get('decision_valuations',{})
   result['valuation_summary']=worksheet.get('valuation_summary')
   result['reference_close']=sealed('inputs/closing_price.json')
   result['price']=result['reference_close'].get('close') or worksheet.get('inputs',{}).get('user_price_USD_per_share')
   return result
  except (OSError,ValueError):
   return None
 def latest(self):
  manifests=sorted(self.output.glob('*/manifest.json'),key=lambda p:p.stat().st_mtime,reverse=True)
  for path in manifests:
   if self.summary(path.parent) is not None:
    folder=str(path.parent)
    with self.lock:
     for identifier,job in self.jobs.items():
      if job['status']=='completed' and job['folder']==folder:
       return {'id':identifier}
     identifier=uuid4().hex
     self.jobs[identifier]={'id':identifier,'status':'completed','lines':['Opened a completed saved desk report.'],'folder':folder,'error':None}
    return {'id':identifier}
  raise ValueError('No completed saved desk report is available')

def handler(jobs,*,public_origin=None,public_desk=None):
 workspaces={}
 workspace_lock=threading.Lock()

 class Handler(BaseHTTPRequestHandler):
  def log_message(self,*args):pass
  def setup(self):
   if public_desk is not None:self.request.settimeout(15)
   super().setup()
  def handle_one_request(self):
   self.visitor=None
   self.visitor_cookie=None
   self.visitor_started=False
   try:
    super().handle_one_request()
   finally:
    if self.visitor is not None:
     public_desk.release(self.visitor,discard=bool(self.visitor_cookie and not self.visitor_started))
  def workspace(self,*,create=False):
   if public_desk is not None:
    if self.visitor is None:
     cookies=SimpleCookie()
     try:
      cookies.load(self.headers.get('Cookie',''))
     except CookieError:
      cookies.clear()
     cookie=cookies.get(public_desk.cookie_name)
     self.visitor,self.visitor_cookie=public_desk.lookup(cookie.value if cookie else None,create=create)
    return self.visitor.jobs
   if public_origin is None:
    return jobs
   # Caddy sets this header after authenticating. Both processes share loopback.
   names=self.headers.get_all('X-Desk-User',[])
   if len(names)!=1 or not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,63}',names[0]):
    raise PermissionError('An authenticated desk account is required.')
   name=names[0]
   with workspace_lock:
    if name not in workspaces:
     workspaces[name]=Jobs(jobs.output/name,jobs.env_file,limit_active=True)
    return workspaces[name]
  def send(self,status,text,kind='application/json',*,published=False):
   data=text.encode();self.send_response(status);self.send_header('Content-Type',kind+'; charset=utf-8');self.send_header('Content-Length',str(len(data)));self.send_header('X-Content-Type-Options','nosniff');self.send_header('Cache-Control','no-store')
   script_policy="'none'" if published else "'self' 'unsafe-inline'"
   self.send_header('Content-Security-Policy',f"default-src 'self'; script-src {script_policy}; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'")
   if self.visitor_cookie and status<400:
    self.send_header('Set-Cookie',self.visitor_cookie)
    self.visitor_started=True
   self.end_headers();self.wfile.write(data)
  def do_GET(self):
   request=urlparse(self.path)
   path=request.path
   try:
    if public_desk is None:jobs=self.workspace()
    if path=='/':
     html=(PROJECT/'web/index.html').read_text(encoding='utf-8')
     if public_desk is not None:html=html.replace('<body>','<body data-public-desk>')
     return self.send(200,html,'text/html')
    if path in ('/review.js','/assumption_chat.js','/thesis_tracking.js'):
     return self.send(200,(PROJECT/'web'/path[1:]).read_text(encoding='utf-8'),'application/javascript')
    if public_desk is not None:jobs=self.workspace()
    if path=='/api/latest':return self.send(200,json.dumps(jobs.latest()))
    published=re.fullmatch(r'/api/published/([0-9a-f]{32})/([0-9a-f]{64})',path)
    if published:return self.send(200,jobs.published_report(*published.groups()),'text/html',published=True)
    m=re.fullmatch(r'/api/(status|report|packet|review)/([0-9a-f]{32})',path)
    if not m:return self.send(404,json.dumps({'error':'Not found'}))
    if m[1]=='packet':return self.send(200,jobs.packet(m[2]))
    if m[1]=='report':
     report=jobs.report(m[2])
     if request.query=='view=compact':
      from integrated_desk.statement_highlights import grouped_highlights
      report=grouped_highlights(report)
     return self.send(200,report,'text/markdown')
    if m[1]=='review':return self.send(200,json.dumps(jobs.review(m[2]),ensure_ascii=False))
    job=jobs.get(m[2])
    if job['status']=='completed' and job['folder']:
     job['summary']=jobs.summary(Path(job['folder']))
    return self.send(200,json.dumps(job))
   except PermissionError:self.send(403,json.dumps({'error':'An authenticated desk account is required.'}))
   except (KeyError,ValueError,FileNotFoundError) as exc:self.send(404,json.dumps({'error':str(exc)}))
  def do_POST(self):
   route=urlparse(self.path).path
   review=re.fullmatch(r'/api/review/([0-9a-f]{32})',route)
   if route not in ('/api/run','/api/chat','/api/assumptions') and not review:return self.send(404,json.dumps({'error':'Not found'}))
   origin=self.headers.get('Origin')
   host=self.headers.get('Host','')
   if public_origin is not None:
    if origin!=public_origin:
     return self.send(403,json.dumps({'error':'Use the hosted desk page.'}))
   else:
    expected='http://'+host
    if (origin and origin!=expected) or ((review or route=='/api/assumptions') and (origin!=expected or host not in (
        f'127.0.0.1:{self.server.server_port}',f'localhost:{self.server.server_port}'))):
     return self.send(403,json.dumps({'error':'Use the local desk page'}))
   try:
    length=int(self.headers.get('Content-Length','0'))
    limit=196608 if route=='/api/chat' or review else 24576
    if not 0<length<=limit:raise ValueError('Invalid request size')
    data=json.loads(self.rfile.read(length))
    if not isinstance(data,dict):raise ValueError('Expected a JSON object')
    starting_assumptions=route=='/api/assumptions' and data.get('report_id') is None and isinstance(data.get('message'),str)
    jobs=self.workspace(create=route=='/api/run' or starting_assumptions)
    if review:
     if public_desk is not None and data.get('action')=='publish':
      result=public_desk.publish(self.visitor,review[1],data)
     else:
      result=jobs.update_review(review[1],data)
     return self.send(200,json.dumps(result,ensure_ascii=False))
    if route=='/api/assumptions':
     report_id=data.get('report_id')
     if report_id is not None and (not isinstance(report_id,str) or not re.fullmatch(r'[0-9a-f]{32}',report_id)):
      raise ValueError('Choose a saved report for the valuation preview.')
     def draft():
      return jobs.draft_assumptions(data.get('ticker'),data.get('message'),data.get('previous'),report_id,
                                    forecast_edits=data.get('forecast_edits'),weights=data.get('weights'))
     result=public_desk.chat(draft) if public_desk is not None and data.get('message') is not None else draft()
     return self.send(200,json.dumps(result,ensure_ascii=False))
    if route=='/api/chat':
     question,history=validate_conversation(data)
     report_id=data.get('report_id')
     if isinstance(report_id,str) and re.fullmatch(r'[0-9a-f]{32}',report_id):
      report=jobs.report(report_id)
     else:
      raise ValueError('Open a report before asking a question.')
     env_file=Path(jobs.env_file).expanduser() if jobs.env_file else PROJECT/'.env'
     args=(report,question,history,env_file)
     result=public_desk.chat(answer_question,*args) if public_desk is not None else answer_question(*args)
     return self.send(200,json.dumps(result,ensure_ascii=False))
    peers=data.get('peers','')
    if public_desk is not None and isinstance(peers,str) and len(peers)>180:
     raise ValueError('Enter up to 180 characters of additional peer symbols.')
    args=(str(data.get('target','')).strip(),data.get('mode',DEFAULT_REPORTING_MODE),data.get('price'),peers,
          data.get('forecast_assumptions'),data.get('valuation_policy'),data.get('assumption_draft'),
          data.get('peer_override'),data.get('peer_rationale'))
    job=public_desk.launch(self.visitor,*args) if public_desk is not None else jobs.launch(*args)
    self.send(202,json.dumps({'id':job}))
   except ChatUnavailable as exc:self.send(503,json.dumps({'error':str(exc)}))
   except assumption_chat.AssumptionChatUnavailable as exc:self.send(exc.status,json.dumps({'error':str(exc)}))
   except RunBusy as exc:self.send(429,json.dumps({'error':str(exc)}))
   except PermissionError:self.send(403,json.dumps({'error':'An authenticated desk account is required.'}))
   except ReviewConflict as exc:self.send(409,json.dumps({'error':str(exc)}))
   except (KeyError,FileNotFoundError):self.send(404,json.dumps({'error':'The saved research run is unavailable.'}))
   except (ValueError,TypeError) as exc:self.send(400,json.dumps({'error':str(exc)}))
   except Exception:
    # Keep provider diagnostics and request details off the client-facing page.
    self.send(502,json.dumps({'error':'The assistant could not complete this request. The saved report is unchanged.'}))
 return Handler

def load_render_secret(path):
 if not path.is_file():
  return
 from dotenv import dotenv_values

 values=dotenv_values(path,encoding='utf-8-sig',interpolate=False)
 for name in (*GEMINI_KEY_NAMES,'SEC_USER_AGENT'):
  if not os.environ.get(name,'').strip() and values.get(name):
   os.environ[name]=values[name]


def main():
 parser = argparse.ArgumentParser(description=__doc__)
 parser.add_argument('--port', type=int)
 parser.add_argument('--output', type=Path, default=PROJECT / 'runs')
 parser.add_argument('--env-file', type=Path, default=PROJECT / '.env')
 parser.add_argument('--public-origin', help='HTTPS origin served by the authenticating proxy on shared loopback')
 parser.add_argument('--anonymous', action='store_true', default=os.environ.get('DESK_PUBLIC_ACCESS')=='1',
                     help='Allow live public access using browser sessions')
 args = parser.parse_args()
 if args.anonymous:
  args.public_origin=args.public_origin or os.environ.get('DESK_PUBLIC_ORIGIN') or os.environ.get('RENDER_EXTERNAL_URL')
  if not args.public_origin:
   parser.error('--anonymous requires an HTTPS origin from --public-origin, DESK_PUBLIC_ORIGIN, or RENDER_EXTERNAL_URL')
  if os.environ.get('RENDER')=='true':
   load_render_secret(Path('/etc/secrets/.env'))
 if args.public_origin and not re.fullmatch(r'https://[a-z0-9.-]+(?::[0-9]+)?',args.public_origin):
  parser.error('--public-origin must be an HTTPS origin, without a path or trailing slash')
 try:
  port=args.port if args.port is not None else int(os.environ.get('PORT','8080') if args.anonymous else '8080')
  public_desk=(PublicDesk(args.env_file,int(os.environ.get('DESK_DAILY_RUNS','8')),
                         int(os.environ.get('DESK_DAILY_CHATS','30'))) if args.anonymous else None)
 except ValueError:
  parser.error('PORT, DESK_DAILY_RUNS and DESK_DAILY_CHATS must be integers')
 address='0.0.0.0' if args.anonymous else '127.0.0.1'
 server = ThreadingHTTPServer((address, port),handler(Jobs(args.output, args.env_file),
                              public_origin=args.public_origin,public_desk=public_desk))
 print(f'Equity Research Desk: http://127.0.0.1:{server.server_port}', flush=True)
 try:server.serve_forever()
 except KeyboardInterrupt:pass
 finally:server.server_close()
if __name__=='__main__':main()
