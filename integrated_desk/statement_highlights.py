"""Group verified statement rows for the reader-facing research draft."""
from collections import defaultdict
from decimal import Decimal
import re


HEADING = re.compile(r'^### Financial statement highlights[ \t]*\n(?:\n)?(.*?)(?=^#{1,3} |\Z)', re.M | re.S)
FACT = re.compile(
    r'- (?P<issuer>[^|\n]+?) \| (?P<metric>.+) \((?P<window>current period|prior period|'
    r'current year to date|prior year to date)\): (?P<value>-?[\d,]+(?:\.\d+)?) '
    r'\[source: (?P<entity>\w+) (?P<tag>us-gaap:\w+); start=(?P<start>None|\d{4}-\d{2}-\d{2}); '
    r'end=(?P<end>\d{4}-\d{2}-\d{2}); filing=(?P<filing>[\w-]+); unit=(?P<unit>[^]\n]+)\]'
)
RATIO = re.compile(r'- (?P<name>\w+): (?P<calculation>.+?) \[source: (?P<entity>\w+) (?:us-gaap:).+\]')
LEGACY_MISSING = re.compile(r'- (?P<metric>\w+): unavailable\.')


def label(name):
    text = name.replace('_pct', ' (%)').replace('_USD', ' (USD)').replace('_', ' ')
    return re.sub(r'\b(?:usd|eps|ebitda|gaap)\b', lambda match: match[0].upper(), text.capitalize())


def grouped_highlights(report):
    def grouped(match):
        facts = defaultdict(list)
        ratios, other, pending = [], [], []
        missing = defaultdict(list)
        issuers = {}
        previous_issuer = None
        for line in match[1].splitlines():
            if fact := FACT.fullmatch(line):
                issuer, window, start, end, filing = (fact[key] for key in ('issuer', 'window', 'start', 'end', 'filing'))
                if pending:
                    if issuer == previous_issuer:
                        missing[issuer].extend(label(name) for name in pending)
                    else:
                        other.extend(f'- {label(name)}: unavailable.' for name in dict.fromkeys(pending))
                    pending.clear()
                previous_issuer = issuer
                issuers[fact['entity']] = issuer
                value = f"{Decimal(fact['value'].replace(',', '')):,f}"
                facts[issuer, window, start, end, filing].append(
                    f"| {label(fact['metric'])} | {value} | {fact['unit']} | {fact['tag']} |"
                )
            elif ratio := RATIO.fullmatch(line):
                ratios.append(ratio)
            elif unavailable := LEGACY_MISSING.fullmatch(line):
                pending.append(unavailable['metric'])
            elif line.strip():
                other.append(line)
        other.extend(f'- {label(name)}: unavailable.' for name in dict.fromkeys(pending))
        if not facts:
            return match[0]
        lines = ['### Financial statement highlights', '']
        for (issuer, window, start, end, filing), rows in facts.items():
            period = f'As of {end}' if start == 'None' else f'{start} to {end}'
            lines += [f'**{issuer} · {window.capitalize()} · {period} · SEC filing {filing}**', '',
                      '| Metric | Reported value | Unit | XBRL tag |', '| --- | ---: | --- | --- |',
                      *rows, '']
        if ratios:
            lines += ['**Calculated metrics**', '']
            for ratio in ratios:
                prefix = issuers.get(ratio['entity'], ratio['entity'])
                lines.append(f"- {prefix} · {label(ratio['name'])} · {ratio['calculation']}")
            lines += ['', 'The Analyst Research Packet records the exact inputs and citations for each calculation.', '']
        if missing:
            lines += ['**Unavailable inputs in the saved draft**', '']
            lines.extend(f"- {issuer} · {', '.join(dict.fromkeys(names))}." for issuer, names in missing.items())
            lines.append('')
        if other:
            lines += [*other, '']
        return '\n'.join(lines) + '\n'

    return HEADING.sub(grouped, report)
