"""Conservative, append-only promotion for experimental model books only."""
from datetime import date, datetime
import json
import math
from zoneinfo import ZoneInfo

MIN_SESSIONS = 20
MIN_EXITS = 30


def evidence(rows, timezone):
    """Compare realized after-cost P&L on exactly the same forward sessions.

    Input rows: (session, contender P&L, incumbent P&L, contender exits).
    Unverified or unmatched sessions must not be supplied as zero returns.
    """
    improvement = [candidate - incumbent for _, candidate, incumbent, _ in rows]
    return dict(sessions=len(rows), exits=sum(x[3] for x in rows),
                contender_net=sum(x[1] for x in rows),
                incumbent_net=sum(x[2] for x in rows),
                positive_sessions=sum(x > 0 for x in improvement),
                lower_half_improvement=sum(improvement[:len(rows)//2]),
                upper_half_improvement=sum(improvement[len(rows)//2:]), timezone=timezone)


def qualifies(e):
    return (e['sessions'] >= MIN_SESSIONS and e['exits'] >= MIN_EXITS
            and e['contender_net'] > max(0, e['incumbent_net'])
            and e['positive_sessions'] * 3 >= e['sessions'] * 2
            and min(e['lower_half_improvement'], e['upper_half_improvement']) > 0)


def review(book, evaluation, lane, contender, incumbent, manifest, now, *, timezone='Asia/Kolkata'):
    """Advance a dedicated experiment's version pointer; never move cash or positions.

    `evaluation` is an independent audit database. The caller must provide a
    preregistered manifest of complete sessions where both versions were active
    in *independent* equal-capital books. A shared ledger cannot be substituted.
    """
    if not lane.startswith('experimental:') or not contender or not incumbent or contender == incumbent:
        raise ValueError('Only distinct experimental versions can be compared')
    days = sorted(manifest)
    today = datetime.fromtimestamp(now, ZoneInfo(timezone)).date()
    if not days or any(date.fromisoformat(day) >= today for day in days):
        return False
    if any(not math.isfinite(c) or not math.isfinite(i) or type(n) is not int or n < 0
           for c,i,n in manifest.values()):
        raise ValueError('Invalid forward evaluation evidence')
    stats = evidence([(day, *manifest[day]) for day in days], timezone)
    if not qualifies(stats):
        return False
    evaluation.execute('''create table if not exists experiment_version_events(
        id integer primary key, lane text not null, version text not null, previous text,
        at real not null, kind text not null, evidence text not null)''')
    with evaluation:
        evaluation.execute('begin immediate')
        current = evaluation.execute('select version from experiment_version_events where lane=? order by id desc limit 1',(lane,)).fetchone()
        if (current[0] if current else book) != incumbent:
            return False
        evaluation.execute('insert into experiment_version_events values(null,?,?,?,?,?,?)',
                           (lane,contender,incumbent,now,'promotion',json.dumps({**stats,'start':days[0],'end':days[-1]},allow_nan=False)))
    return True


def rollback(db, lane, now, reason):
    if not lane.startswith('experimental:') or not reason.strip():
        raise ValueError('Experimental rollback requires a reason')
    if not db.execute("select 1 from sqlite_master where name='experiment_version_events'").fetchone():
        return False
    with db:
        db.execute('begin immediate')
        last = db.execute('select version,previous,kind from experiment_version_events where lane=? order by id desc limit 1',(lane,)).fetchone()
        if not last or last[2] != 'promotion' or not last[1]:
            return False
        db.execute('insert into experiment_version_events values(null,?,?,?,?,?,?)',
                   (lane,last[1],last[0],now,'rollback',json.dumps(dict(reason=reason))))
    return True
