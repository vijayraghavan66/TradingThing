from datetime import datetime
from decimal import Decimal as D

from app.intel.bse_validation import IST, aligned_price, eligible_listing, session_open


def test_bse_calendar_and_rounding_are_venue_specific():
    def opened(wall):
        return session_open(datetime.fromisoformat(wall).replace(tzinfo=IST).timestamp())
    assert opened('2026-02-01T10:00')
    assert not opened('2026-11-08T10:00')
    assert opened('2026-11-08T14:20')
    assert not opened('2026-11-08T15:30')
    assert not opened('2026-12-25T10:00')
    assert not opened('2027-01-04T10:00')
    row = dict(segment='BSE_EQ', isin='INE002A01018', instrument_key='BSE_EQ|INE002A01018',
               lot_size=1, instrument_type='A', tick_size=5.0)
    assert eligible_listing(row) == ('BSE_EQ|INE002A01018','A',D('.05'))
    assert eligible_listing(dict(row,segment='NSE_EQ')) is None
    assert eligible_listing(dict(row,instrument_type='X')) is None
    assert aligned_price(D('100.028'),D('.05'),'BUY') == D('100.05')
    assert aligned_price(D('100.028'),D('.05'),'SELL') == D('100.00')
