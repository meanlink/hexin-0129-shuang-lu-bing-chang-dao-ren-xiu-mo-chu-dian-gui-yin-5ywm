"""把磨台结束时刻转换成批内时钟及回访截止。"""
import json
import math
from runtime.errors import BusinessError
from runtime.records import active, expect, pick, read, require, rows, terms


FIELDS = ('desk', 'plan', 'date_key', 'clock_start', 'clock_end', 'max_follow_up', 'revision_note')
TABLE = 'grind_batches'


def values_for(conn, body):
    values = {
        'desk': read(body, 'desk', 'code'),
        'plan': read(body, 'plan', 'choice:rental:training:freestyle'),
        'date_key': read(body, 'date_key', 'code'),
        'clock_start': read(body, 'clock_start', 'int:0:1000000'),
        'clock_end': read(body, 'clock_end', 'int:1:1000000'),
        'max_follow_up': read(body, 'max_follow_up', 'int:1:10000'),
        'revision_note': read(body, 'revision_note', 'text'),
    }
    if values['clock_end'] <= values['clock_start']:
        raise BusinessError('Grinding shift must have positive duration')
    return values


def current(conn, body, role):
    """Return the current record, including explicit withdrawal state."""
    return require(conn, TABLE, read(body, 'code', 'code'))


def revisions(conn, body, role):
    item = current(conn, body, role)
    records = rows(conn, """SELECT revision, actor_role, action, recorded_at, snapshot
        FROM grind_batches_revisions WHERE code=? ORDER BY revision DESC""", (item['code'],))
    for row in records:
        row['snapshot'] = json.loads(row['snapshot'])
    return {'code': item['code'], 'revisions': records}


def remember(conn, code, role, action):
    item = require(conn, TABLE, code)
    snapshot = json.dumps(item, ensure_ascii=False, sort_keys=True)
    conn.execute(
        "INSERT INTO grind_batches_revisions(code, revision, actor_role, action, snapshot) VALUES (?,?,?,?,?)",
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
        'INSERT INTO grind_batches(code, desk, plan, date_key, clock_start, clock_end, max_follow_up, revision_note) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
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
        'UPDATE grind_batches SET desk=?, plan=?, date_key=?, clock_start=?, clock_end=?, max_follow_up=?, revision_note=?, revision=revision+1 WHERE code=?',
        (*(values[name] for name in FIELDS), previous['code']),
    )
    return remember(conn, previous['code'], role, 'revised')


def withdraw(conn, body, role):
    expect(body, ('code', 'if_revision'))
    previous = checked_revision(conn, body)
    conn.execute(
        'UPDATE grind_batches SET withdrawn=1, revision=revision+1 WHERE code=?',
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
    matches = rows(conn, f'SELECT * FROM grind_batches WHERE {where_sql} ORDER BY code LIMIT ?', (*values, limit + 1))
    return {'items': matches[:limit], 'next': matches[limit-1]['code'] if len(matches) > limit else None}


def values_for_filter(column, body):
    policies = {'desk': 'code', 'plan': 'choice:rental:training:freestyle', 'date_key': 'code', 'clock_start': 'int:0:1000000', 'clock_end': 'int:1:1000000', 'max_follow_up': 'int:1:10000', 'revision_note': 'text'}
    return read(body, column, policies[column])


def evaluate(conn, body, role):
    batch = require(conn,TABLE,read(body,'code','code'),live=True)
    finished = read(body,'finished','int:0:1000000')
    if not batch['clock_start']<=finished<=batch['clock_end']:
        return {'status':'outside_grind_shift','through':None}
    return {'status':'within_grind_shift','through':finished+batch['max_follow_up'],
            'batch_revision':batch['revision'],'date':batch['date_key']}
