"""Upstox V3 read-only feed for the NSE decision-time observer."""
from collections import defaultdict
from datetime import datetime, timezone
from inspect import signature
import json
import math
from urllib.parse import urlsplit

from websockets.sync.client import connect

from app.core.market_calendar import active_session_end
from app.intel.decision_time import Bar, STEP
from app.intel.entry_shadow_worker import BBO

MINUTE = 60


def session(ts):
    end = active_session_end(datetime.fromtimestamp(ts, timezone.utc))
    return end.timestamp() if end else None


def minute(row, stamp):
    t = row.ts // 1000
    if (row.interval != 'I1' or row.ts % 60000 or not 0 <= stamp-t < 120
            or not all(map(math.isfinite, (row.open, row.high, row.low, row.close)))
            or not 0 < row.low <= min(row.open,row.close) <= max(row.open,row.close) <= row.high
            or row.vol <= 0):
        return None
    return Bar(t,row.high,row.low,row.close,row.vol)


class Aggregation:
    """Confirm a minute only on a newer minute; never fill an absent slot."""
    def __init__(self):
        self.active = {}
        self.closed = defaultdict(dict)
        self.gaps = 0

    def update(self, symbol, bar):
        sid = session(bar.ts)
        if sid is None or session(bar.ts+59) != sid:
            return None
        old = self.active.get(symbol)
        if old and bar.ts < old.ts:
            return None
        self.active[symbol] = bar
        if not old or bar.ts == old.ts:
            return None
        window = self.closed[symbol]
        if bar.ts != old.ts+60 or session(old.ts) != sid:
            if session(old.ts) == sid:
                self.gaps += 1
            window.clear()
            return None
        group = old.ts//STEP*STEP
        window[old.ts] = old
        if bar.ts % STEP:
            return None
        minutes = [window.get(t) for t in range(group,group+STEP,60)]
        window.clear()
        if any(m is None for m in minutes):
            self.gaps += 1
            return None
        return Bar(group,max(m.h for m in minutes),min(m.l for m in minutes),minutes[-1].c,sum(m.v for m in minutes))


def quote(row, epoch):
    try:
        b = row.marketLevel.bidAskQuote[0]
    except IndexError:
        return None
    trade = row.ltpc.ltt/1000
    depth = min(b.bidQ*b.bidP,b.askQ*b.askP)
    turnover = row.vtt*row.ltpc.ltp
    if (0 <= epoch-trade <= 60 and 0 < b.bidP <= b.askP and depth > 0 and turnover > 0
            and all(map(math.isfinite,(b.bidP,b.askP,depth,turnover)))):
        return BBO(epoch,b.bidP,b.askP,depth,turnover)
    return None


def socket(http, token, keys):
    response = http.get('https://api.upstox.com/v3/feed/market-data-feed/authorize',
                        headers={'Authorization': 'Bearer '+token})
    response.raise_for_status()
    uri = response.json()['data']['authorized_redirect_uri']
    parsed = urlsplit(uri)
    if (parsed.scheme != 'wss' or parsed.hostname != 'wsfeeder-api.upstox.com'
            or parsed.port not in (443,None) or parsed.username is not None or parsed.fragment):
        raise ValueError('Unexpected market-feed destination')
    # Upstox sends server pings. The caller watches fresh data independently;
    # client-originated pings were timing out during otherwise active sessions.
    parameters = signature(connect).parameters
    options = {k: None for k in ('ping_interval', 'proxy') if k in parameters}
    return connect(uri, open_timeout=10, close_timeout=2, max_queue=32, max_size=2**21, **options)


def subscribe(ws, keys):
    ws.send(json.dumps(dict(guid='papertrade-decision-research',method='sub',
                           data=dict(mode='full',instrumentKeys=list(keys)))).encode())


def frame(raw, seen):
    from upstox_client.feeder.proto.MarketDataFeedV3_pb2 import FeedResponse, live_feed

    message = FeedResponse.FromString(raw)
    epoch = message.currentTs / 1000
    if message.type != live_feed or not 0 <= seen-epoch <= 10:
        return
    for key, feed in message.feeds.items():
        if not feed.fullFeed.HasField('marketFF'):
            continue
        row = feed.fullFeed.marketFF
        yield key, quote(row, epoch), next((b for r in row.marketOHLC.ohlc if (b := minute(r, epoch))), None)
