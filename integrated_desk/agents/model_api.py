"""Google Gemini transport and request budgeting for Analyst Guardrails."""
from __future__ import annotations

from dataclasses import dataclass
import json
import logging
import os
from functools import lru_cache

GEMINI_BASE_URL = 'https://generativelanguage.googleapis.com/v1beta/openai'
ROLE_OUTPUT_TOKENS = {'Financial Analyst':16384, 'Strategy Manager':16384}


@dataclass(frozen=True)
class Settings:
    model: str
    backend: str
    max_tokens: int
    timeout_seconds: int
    context_window: int = 65536
    context_margin: int = 2048


GEMINI_SETTINGS = Settings('gemini-3.5-flash-lite', 'gemini', 8192, 240)
GEMINI_KEY_NAMES = ('GOOGLE_API_KEY', 'GEMINI_API_KEY')
API_ENV_NAMES = (*GEMINI_KEY_NAMES, 'SEC_USER_AGENT', 'FINANCIAL_DATASETS_API_KEY', 'LSEG_APP_KEY',
                 'WRDS_USERNAME', 'WRDS_PASSWORD')
GEMINI_KEY_ERROR = 'Set GOOGLE_API_KEY or GEMINI_API_KEY in the desk .env for Google Gemini.'


def load_api_config(env_file):
    """Read live configuration without reporting raw dotenv entries."""
    from dotenv import dotenv_values

    try:
        saved = dotenv_values(env_file.expanduser(), encoding='utf-8-sig', interpolate=False)
    except (OSError, UnicodeError):
        raise ValueError('Could not read the desk .env as UTF-8.') from None
    config = {name: (os.environ.get(name, '').strip() or (saved.get(name) or '').strip())
              for name in API_ENV_NAMES}
    key = next((config[name] for name in GEMINI_KEY_NAMES
                if config[name] and config[name] != 'paste-here'
                and not config[name].startswith('sk-')), '')
    if not key:
        if any(config[name].startswith('sk-') for name in GEMINI_KEY_NAMES):
            raise ValueError('The configured Gemini variable contains an OpenAI key. Use a Google AI Studio key.')
        if any(value is None and name.startswith(('AQ.', 'AIza', 'sk-'))
               for name, value in saved.items()):
            raise ValueError('Found a credential on a standalone line in .env. Set GEMINI_API_KEY to your Google AI Studio key using NAME=value.')
        raise ValueError(GEMINI_KEY_ERROR)
    config['gemini_key'] = key
    return config


def verify_gemini_access(key):
    """Check access to the same endpoint and model used by research."""
    from openai import APIConnectionError, APIStatusError

    try:
        with client_for(key) as client:
            client.models.retrieve(GEMINI_SETTINGS.model, timeout=15)
    except APIStatusError as error:
        if error.status_code in (400, 401, 403):
            raise ValueError(f'Gemini rejected access (HTTP {error.status_code}). Check the key and its permissions in Google AI Studio.') from None
        if error.status_code == 404:
            raise ValueError(f'Gemini model {GEMINI_SETTINGS.model} is unavailable to this project (HTTP 404).') from None
        raise ValueError(f'Gemini access check failed (HTTP {error.status_code}).') from None
    except APIConnectionError:
        raise ValueError('Could not reach the Gemini API.') from None


def client_for(key):
    from openai import OpenAI
    import httpx
    # Request/response headers must never enter debug logs, including when a
    # caller has OPENAI_LOG=debug in their shell. Audit logs are handled separately.
    for name in ('openai','openai._base_client','httpx','httpcore'):
        logging.getLogger(name).setLevel(logging.WARNING)
    config = GEMINI_SETTINGS
    return OpenAI(api_key=key,base_url=GEMINI_BASE_URL,
                  max_retries=0,timeout=config.timeout_seconds,
                  http_client=httpx.Client(follow_redirects=False))


def check_client_origin(client):
    url = getattr(client,'base_url',None)
    if url is not None and str(url).rstrip('/') != GEMINI_BASE_URL:
        raise ValueError('Model client must target the selected provider endpoint.')


def request_parameters(model, instructions, packet, schema, *, role=None, config=None):
    config = config or GEMINI_SETTINGS
    kwargs = {'model':model,'messages':[{'role':'system','content':instructions},
                                      {'role':'user','content':json.dumps(packet,ensure_ascii=False,separators=(',',':'))}],
              'max_tokens':ROLE_OUTPUT_TOKENS.get(role,config.max_tokens),'stream':False}
    kwargs['response_format'] = {'type':'json_schema','json_schema':{
        'name':'node_output','schema':schema}}
    return kwargs


@lru_cache(maxsize=1)
def local_encoder():
    import tiktoken
    return tiktoken.get_encoding('o200k_harmony')


def request_budget(body, *, config=None):
    """Conservative local budget, including schema, output allowance and margin.

    The server's exact chat template can differ. Its deployed context window is
    authoritative; never assume an upstream model's larger advertised capacity.
    """
    config=config or GEMINI_SETTINGS; encoder=local_encoder()
    messages=sum(len(encoder.encode(row['content'],disallowed_special=())) for row in body['messages'])
    schema=body.get('response_format') or body.get('extra_body',{})
    schema_tokens=len(encoder.encode(json.dumps(schema,separators=(',',':')),disallowed_special=()))
    estimated=messages+schema_tokens+512
    output=body.get('max_tokens',config.max_tokens)
    return {'estimated_input_tokens':estimated,'requested_output_tokens':output,
            'safety_margin_tokens':config.context_margin,'context_window':config.context_window,
            'fits':estimated+output+config.context_margin<=config.context_window,
            'tokenizer':'o200k_harmony','schema_tokens_included':True}
