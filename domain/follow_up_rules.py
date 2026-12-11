"""结合实时余量和批次回访阈值，给当前滑具安排下次复检。"""
import json
import math
from runtime.errors import BusinessError
from runtime.records import active, expect, pick, read, require, rows, terms


FIELDS = ('batch', 'allow_rate', 'prior_ok', 'prior_flag', 'samples_min', 'guard_minutes', 'reviewer')
TABLE = 'follow_up_rules'


def values_for(conn, body):
    values = {
        'batch': read(body, 'batch', 'code'),
        'allow_rate': read(body, 'allow_rate', 'real:0:1'),
        'prior_ok': read(body, 'prior_ok', 'int:1:10000'),
        'prior_flag': read(body, 'prior_flag', 'int:1:10000'),
        'samples_min': read(body, 'samples_min', 'int:1:1000'),
        'guard_minutes': read(body, 'guard_minutes', 'int:0:100000'),
        'reviewer': read(body, 'reviewer', 'text'),
    }
    require(conn, 'grind_batches', values['batch'], live=True)

    return values


def current(conn, body, role):
    """Return the current record, including explicit withdrawal state."""
    return require(conn, TABLE, read(body, 'code', 'code'))


def revisions(conn, body, role):
    item = current(conn, body, role)
    records = rows(conn, """SELECT revision, actor_role, action, recorded_at, snapshot
        FROM follow_up_rules_revisions WHERE code=? ORDER BY revision DESC""", (item['code'],))
    for row in records:
        row['snapshot'] = json.loads(row['snapshot'])
    return {'code': item['code'], 'revisions': records}


def remember(conn, code, role, action):
    item = require(conn, TABLE, code)
    snapshot = json.dumps(item, ensure_ascii=False, sort_keys=True)
    conn.execute(
        "INSERT INTO follow_up_rules_revisions(code, revision, actor_role, action, snapshot) VALUES (?,?,?,?,?)",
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
        'INSERT INTO follow_up_rules(code, batch, allow_rate, prior_ok, prior_flag, samples_min, guard_minutes, reviewer) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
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
        'UPDATE follow_up_rules SET batch=?, allow_rate=?, prior_ok=?, prior_flag=?, samples_min=?, guard_minutes=?, reviewer=?, revision=revision+1 WHERE code=?',
        (*(values[name] for name in FIELDS), previous['code']),
    )
    return remember(conn, previous['code'], role, 'revised')


def withdraw(conn, body, role):
    expect(body, ('code', 'if_revision'))
    previous = checked_revision(conn, body)
    conn.execute(
        'UPDATE follow_up_rules SET withdrawn=1, revision=revision+1 WHERE code=?',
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
    matches = rows(conn, f'SELECT * FROM follow_up_rules WHERE {where_sql} ORDER BY code LIMIT ?', (*values, limit + 1))
    return {'items': matches[:limit], 'next': matches[limit-1]['code'] if len(matches) > limit else None}


def values_for_filter(column, body):
    policies = {'batch': 'code', 'allow_rate': 'real:0:1', 'prior_ok': 'int:1:10000', 'prior_flag': 'int:1:10000', 'samples_min': 'int:1:1000', 'guard_minutes': 'int:0:100000', 'reviewer': 'text'}
    return read(body, column, policies[column])


def evaluate(conn, body, role):
    from domain import skater_feedback,skate_pairs
    rule = require(conn,TABLE,read(body,'code','code'),live=True)
    at = read(body,'at','int:0:1000000')
    check = skate_pairs.evaluate(conn,{'code':read(body,'skate','code'),'upcoming':read(body,'upcoming','int:0:100000',default=0)},role)
    joined = skater_feedback.evaluate(conn,{'batch':rule['batch'],'at':at},role)
    batch = require(conn,'grind_batches',rule['batch'])
    revisions = {'policy_revision':rule['revision'],'batch_revision':batch['revision']}
    if check['status']!='within_cycle':
        return {'status':'send_to_desk','remaining':check['remaining'],**revisions}
    if joined['answers']<rule['samples_min'] or check['series']!=batch['plan']:
        return {'status':'scheduled_only','reason':'insufficient_matched_feedback',**revisions}
    prior = rule['prior_ok']+rule['prior_flag']
    flagged = joined['answers']-joined['satisfied']
    rate = (rule['prior_flag']+flagged)/(prior+joined['answers'])
    preferred = rate > rule['allow_rate'] or check['remaining'] <= rule['guard_minutes']
    return {'status':'early_check' if preferred else 'regular_check','review_probability':round(rate,8),
            'remaining':check['remaining'],'matched':joined['answers'],'skate_revision':check['skate_revision'],**revisions}
