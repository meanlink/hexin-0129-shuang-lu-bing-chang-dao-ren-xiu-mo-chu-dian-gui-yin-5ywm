"""按回访时钟和冰刀实物码排除重复与越窗回答，分类修磨满意度。"""
import json
import math
from runtime.errors import BusinessError
from runtime.records import active, expect, pick, read, require, rows, terms


FIELDS = ('touch', 'skate', 'reported', 'kind', 'participant', 'trace_key', 'consent')
TABLE = 'skater_feedback'


def values_for(conn, body):
    values = {
        'touch': read(body, 'touch', 'code'),
        'skate': read(body, 'skate', 'code'),
        'reported': read(body, 'reported', 'int:0:1000000'),
        'kind': read(body, 'kind', 'choice:satisfied:skipped:needs_review'),
        'participant': read(body, 'participant', 'code'),
        'trace_key': read(body, 'trace_key', 'code'),
        'consent': read(body, 'consent', 'flag'),
    }
    require(conn, 'service_touches', values['touch'], live=True)
    require(conn, 'skate_pairs', values['skate'], live=True)

    return values


def current(conn, body, role):
    """Return the current record, including explicit withdrawal state."""
    return require(conn, TABLE, read(body, 'code', 'code'))


def revisions(conn, body, role):
    item = current(conn, body, role)
    records = rows(conn, """SELECT revision, actor_role, action, recorded_at, snapshot
        FROM skater_feedback_revisions WHERE code=? ORDER BY revision DESC""", (item['code'],))
    for row in records:
        row['snapshot'] = json.loads(row['snapshot'])
    return {'code': item['code'], 'revisions': records}


def remember(conn, code, role, action):
    item = require(conn, TABLE, code)
    snapshot = json.dumps(item, ensure_ascii=False, sort_keys=True)
    conn.execute(
        "INSERT INTO skater_feedback_revisions(code, revision, actor_role, action, snapshot) VALUES (?,?,?,?,?)",
        (code, item['revision'], role, action, snapshot),
    )
    return item


def register(conn, body, role):
    code = read(body, 'code', 'code')
    expect(body, ('code', *FIELDS))
    if pick(conn, TABLE, code):
        raise BusinessError('Existing code has its own revision history', code='duplicate_code')
    values = values_for(conn, body)
    conn.execute(
        'INSERT INTO skater_feedback(code, touch, skate, reported, kind, participant, trace_key, consent) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
        (code, *(values[name] for name in FIELDS)),
    )
    return remember(conn, code, role, 'registered')


def checked_revision(conn, body):
    code = read(body, 'code', 'code')
    previous = require(conn, TABLE, code, live=True)
    expected = read(body, 'if_revision', 'int:1:1000000000')
    if expected != previous['revision']:
        raise BusinessError('Revision moved, refresh before changing this record', code='stale_revision')
    return previous


def revise(conn, body, role):
    expect(body, ('code', 'if_revision', *FIELDS))
    previous = checked_revision(conn, body)
    values = values_for(conn, {**previous, **body})
    if all(previous[name] == values[name] for name in FIELDS):
        return previous
    conn.execute(
        'UPDATE skater_feedback SET touch=?, skate=?, reported=?, kind=?, participant=?, trace_key=?, consent=?, revision=revision+1 WHERE code=?',
        (*(values[name] for name in FIELDS), previous['code']),
    )
    return remember(conn, previous['code'], role, 'revised')


def withdraw(conn, body, role):
    expect(body, ('code', 'if_revision'))
    previous = checked_revision(conn, body)
    conn.execute(
        'UPDATE skater_feedback SET withdrawn=1, revision=revision+1 WHERE code=?',
        (previous['code'],),
    )
    return remember(conn, previous['code'], role, 'withdrawn')


def browse(conn, body, role):
    limit = read(body, 'limit', 'int:1:100', default=30)
    cursor = read(body, 'after', 'code', default=None)
    where = ['withdrawn=0']
    values = []
    if cursor is not None:
        where.append('code > ?')
        values.append(cursor)
    for column in FIELDS:
        if column in body:
            where.append(column + '=?')
            values.append(values_for_filter(column, body))
    expect(body, ('limit', 'after', *FIELDS))
    where_sql = ' AND '.join(where)
    matches = rows(conn, f'SELECT * FROM skater_feedback WHERE {where_sql} ORDER BY code LIMIT ?', (*values, limit + 1))
    return {'items': matches[:limit], 'next': matches[limit-1]['code'] if len(matches) > limit else None}


def values_for_filter(column, body):
    policies = {'touch': 'code', 'skate': 'code', 'reported': 'int:0:1000000', 'kind': 'choice:satisfied:skipped:needs_review', 'participant': 'code', 'trace_key': 'code', 'consent': 'flag'}
    return read(body, column, policies[column])


def evaluate(conn, body, role):
    from domain import order_windows
    batch = read(body,'batch','code')
    now = read(body,'at','int:0:1000000')
    require(conn,'grind_batches',batch)
    events = rows(conn,"""SELECT f.*, t.skate AS service_skate FROM skater_feedback f
           JOIN service_touches t ON t.code=f.touch WHERE t.batch=? AND f.withdrawn=0
           AND f.reported<=? ORDER BY f.reported DESC,f.code""",(batch,now))
    boards = {}
    latest = {}
    ignored = {}
    for event in events:
        if event['touch'] not in boards:
            boards[event['touch']] = order_windows.report(conn, event['touch'])
        window = boards[event['touch']]
        key = (event['service_skate'],event['participant'])
        if window['status']!='accept_feedback':
            ignored[event['code']] = window['status']
        elif event['skate']!=event['service_skate']:
            ignored[event['code']] = 'skate_mismatch'
        elif not event['consent'] or event['kind']=='skipped':
            ignored[event['code']] = 'no_response_consent'
        elif not window['start']<=event['reported']<=window['deadline']:
            ignored[event['code']] = 'outside_feedback_window'
        elif event['code'] not in window['counted']:
            ignored[event['code']] = next(
                (row['verdict'] for row in window['receipts'] if row['code']==event['code']),
                'outside_feedback_window')
        elif key in latest:
            ignored[event['code']] = 'duplicate_participant'
        else:
            latest[key] = event
    counted = sorted(latest.values(),key=lambda item:item['code'])
    return {'status':'joined','answers':len(counted),'satisfied':sum(event['kind']=='satisfied' for event in counted),
            'evidence':[event['code'] for event in counted],'ignored':ignored}
