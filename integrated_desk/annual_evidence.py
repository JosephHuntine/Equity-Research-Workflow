"""Select unambiguous SEC facts from the accession anchoring an annual model."""
from dataclasses import dataclass
from decimal import Decimal

from equity_desk import CURRENT_DEBT_TAGS, NONCURRENT_DEBT_TAGS, fact_rows
from .operating_model import number


@dataclass(frozen=True)
class AnnualEvidence:
    raw: dict
    accession: str
    cik: int
    start: str
    end: str

    def find(self, tags, unit='USD', duration=False, required=True):
        for tag in tags:
            rows = [row for row in fact_rows(self.raw, tag, unit, duration)
                    if row['accn'] == self.accession and row['end'] == self.end
                    and (not duration or row.get('start') == self.start)]
            values = {number(row['val'], tag) for row in rows}
            if len(values) > 1:
                raise ValueError(f'Conflicting annual values for SEC tag {tag}.')
            if values:
                base = f'https://www.sec.gov/Archives/edgar/data/{self.cik}/{self.accession.replace("-", "")}/'
                return {**rows[0], 'tag': 'us-gaap:' + tag, 'unit': unit,
                        'filing_url': base + self.accession + '-index.html'}
        if required:
            raise ValueError(f'Missing matched annual SEC input: {tags[0]}.')
        return None

    def debt_rows(self):
        if combined := self.find(('DebtLongtermAndShorttermCombinedAmount',), required=False):
            return [combined]
        if total_long_term := self.find(('LongTermDebt',), required=False):
            rows = [total_long_term]
        else:
            current = self.find(CURRENT_DEBT_TAGS)
            rows = [current, self.find(NONCURRENT_DEBT_TAGS)]
            # These broader current balances can already cover short-term borrowings.
            if current['tag'] != 'us-gaap:LongTermDebtCurrent':
                return rows
        if short_term := self.find(('ShortTermBorrowings',), required=False):
            rows.append(short_term)
        return rows


def reported_value(row):
    return number(row['val'], row['tag'])


def total(rows):
    return sum((reported_value(row) for row in rows), Decimal(0))
