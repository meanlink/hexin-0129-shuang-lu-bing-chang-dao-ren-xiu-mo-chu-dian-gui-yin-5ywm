"""根据累计上冰时间确定下一次例行检查的余量。"""
import json
import math
from runtime.errors import BusinessError
from runtime.records import active, expect, pick, read, require, rows, terms


FIELDS = ('inventory', 'blade', 'home', 'equivalent_minutes', 'pull_from_rack', 'next_limit')
TABLE = 'skate_pairs'


def values_for(conn, body):
    values = {
        'inventory': read(body, 'inventory', 'code'),
        'blade': read(body, 'blade', 'choice:rental:training:freestyle'),
        'home': read(body, 'home', 'text'),
        'equivalent_minutes': read(body, 'equivalent_minutes', 'int:0:100000'),
        'pull_from_rack': read(body, 'pull_from_rack', 'flag'),
        'next_limit': read(body, 'next_limit', 'int:1:100000'),
    }

    return values


def current(conn, body, role):
    """Return the current record, including explicit withdrawal state."""
    return require(conn, TABLE, read(body, 'code', 'code'))


def revisions(conn, body, role):
    item = current(conn, body, role)
    records = rows(conn, """SELECT revision, actor_role, action, recorded_at, snapshot
        FROM skate_pairs_revisions WHERE code=? ORDER BY revision DESC""", (item['code'],))
    for row in records:
        row['snapshot'] = json.loads(row['snapshot'])
    return {'code': item['code'], 'revisions': records}


def remember(conn, code, role, action):
    item = require(conn, TABLE, code)
    snapshot = json.dumps(item, ensure_ascii=False, sort_keys=True)
    conn.execute(
        "INSERT INTO skate_pairs_revisions(code, revision, actor_role, action, snapshot) VALUES (?,?,?,?,?)",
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
        'INSERT INTO skate_pairs(code, inventory, blade, home, equivalent_minutes, pull_from_rack, next_limit) VALUES (?, ?, ?, ?, ?, ?, ?)',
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
        'UPDATE skate_pairs SET inventory=?, blade=?, home=?, equivalent_minutes=?, pull_from_rack=?, next_limit=?, revision=revision+1 WHERE code=?',
        (*(values[name] for name in FIELDS), previous['code']),
    )
    return remember(conn, previous['code'], role, 'revised')


def withdraw(conn, body, role):
    expect(body, ('code', 'if_revision'))
    previous = checked_revision(conn, body)
    conn.execute(
        'UPDATE skate_pairs SET withdrawn=1, revision=revision+1 WHERE code=?',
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
    matches = rows(conn, f'SELECT * FROM skate_pairs WHERE {where_sql} ORDER BY code LIMIT ?', (*values, limit + 1))
    return {'items': matches[:limit], 'next': matches[limit-1]['code'] if len(matches) > limit else None}


def values_for_filter(column, body):
    policies = {'inventory': 'code', 'blade': 'choice:rental:training:freestyle', 'home': 'text', 'equivalent_minutes': 'int:0:100000', 'pull_from_rack': 'flag', 'next_limit': 'int:1:100000'}
    return read(body, column, policies[column])


def evaluate(conn, body, role):
    skate = require(conn,TABLE,read(body,'code','code'))
    added = read(body,'upcoming','int:0:100000',default=0)
    remaining = max(0, skate['next_limit']-skate['equivalent_minutes']-added)
    if skate['withdrawn'] or skate['pull_from_rack']:
        return {'status':'at_service_desk','remaining':None}
    return {'status':'due' if remaining==0 else 'within_cycle','remaining':remaining,
            'skate_revision':skate['revision'],'series':skate['blade']}
