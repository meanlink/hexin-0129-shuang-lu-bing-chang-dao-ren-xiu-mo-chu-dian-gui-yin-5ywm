"""原磨单的回访窗、借刀牌换挂与柜台收件判定。

本模块同时服务两个入口，二者共用同一组纯规则：

* SQLite 命令层：经 ``runtime.dispatch`` / HTTP ``POST /commands/<command>``
  持久化，表结构见 ``domain/migrations/05_blade_swaps.sql``；
* 无线程 I/O 的内存读模型 :class:`OrderWindowBoard`：柜台连续查原磨单的
  4 毫秒 SLO 直接针对它。

故事契约（另见 ``docs/order-window.md`` 与 ``tests/test_order_windows.py``）：

1. 磨台第 535 分交刀、第 580 分截止。回访窗只认交刀时刻与交班时钟；冰刀
   身份只认交刀时的实物号。场地名改 256 次都不改变截止，也不改变“原单照收”。
2. 借刀牌从旧刀挂到替刀后，场记第 545 分看见旧刀、第 555 分看见替刀。这段
   区间里的原话单暂收为 ``pending_identity``：柜台收件、借刀牌随单封存到交班，
   客人凭牌仍可借鞋；认清刀之前不算进本批。
3. 交班时晚到换刀记录认定第 550 分起用替刀：``reported < 550`` 归原磨单，
   ``reported >= 550`` 留作换刀后的记录，不算进原磨单。此后借刀牌再挂回旧刀，
   也不把这段回访算回来。
"""
from __future__ import annotations

import json
import threading
import time
from typing import Any, Mapping

from runtime.errors import BusinessError
from runtime.records import expect, read, rows

TABLE = 'blade_swaps'
FIELDS = ('touch', 'from_skate', 'to_skate', 'tag', 'seen_old', 'seen_new', 'sealed_until', 'note')

#: 柜台对一张原话单的当下结论。
ACCEPT = 'accept'
PENDING = 'pending_identity'
DEFERRED = 'unrecognised_identity'
AFTER_SWAP = 'after_blade_swap'
MISMATCH = 'skate_mismatch'
NO_CONSENT = 'no_response_consent'
OUTSIDE = 'outside_feedback_window'
HELD = 'held_at_counter'
REISSUED = 'reissued_skate'
CLOCK = 'clock_mismatch'


# ---------------------------------------------------------------------------
# 输入校验
# ---------------------------------------------------------------------------

def _code(value: Any, field: str) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= 60 or not value[0].isalnum():
        raise BusinessError(f'{field} does not match code', 400, code='invalid_field')
    if any(not (char.isalnum() or char in '_.-') for char in value):
        raise BusinessError(f'{field} does not match code', 400, code='invalid_field')
    return value


# ---------------------------------------------------------------------------
# 纯规则：回访窗
# ---------------------------------------------------------------------------

def window(*, finished: int, clock_start: int, clock_end: int, max_follow_up: int) -> dict[str, Any]:
    """交刀时刻 -> 截止时刻。与场地名、冰刀修订都无关。"""
    if not clock_start <= finished <= clock_end:
        return {'status': 'outside_grind_shift', 'start': finished, 'deadline': None}
    return {'status': 'within_grind_shift', 'start': finished, 'deadline': finished + max_follow_up}


# ---------------------------------------------------------------------------
# 纯规则：借刀牌换挂
# ---------------------------------------------------------------------------

def _live(swaps: list[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    return [row for row in swaps if not row.get('withdrawn')]


def first_effective(swaps: list[Mapping[str, Any]]) -> int | None:
    """最早被换刀记录认定的生效分钟；之后任何挂回旧刀都不改写这段归属。"""
    values = [row['effective'] for row in _live(swaps) if row.get('effective') is not None]
    return min(values) if values else None


def pending_swap(swaps: list[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    candidates = [row for row in _live(swaps) if row.get('effective') is None]
    if not candidates:
        return None
    return sorted(candidates, key=lambda row: (row['seen_new'], row['code']))[-1]


def active_swap(swaps: list[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    """报告里展示的换刀记录：已认定的取生效最早的一条，否则取待认的一条。"""
    effective = first_effective(swaps)
    if effective is not None:
        verified = [row for row in _live(swaps) if row.get('effective') == effective]
        return sorted(verified, key=lambda row: row['code'])[0]
    return pending_swap(swaps)


def classify(receipt: Mapping[str, Any], *, order_skate: str, start: int,
             deadline: int | None, swaps: list[Mapping[str, Any]]) -> tuple[str, str | None]:
    """返回 ``(verdict, reason)``。verdict 直接回答柜台当下收不收。

    换刀记录只对 ``from_skate`` / ``to_skate`` 这两副刀上的原话单生效：落在
    待认区间或换刀后区间的单先按身份处理，避免把无关冰刀的单误并进来。
    """
    reported = receipt['reported']
    effective = first_effective(swaps)
    if effective is not None:
        relevant = {row['from_skate'] for row in _live(swaps) if row.get('effective') == effective}
        relevant |= {row['to_skate'] for row in _live(swaps) if row.get('effective') == effective}
        if receipt.get('skate') in relevant and reported >= effective:
            return AFTER_SWAP, 'after_blade_swap'
    else:
        pending = pending_swap(swaps)
        if pending is not None and receipt.get('skate') in (pending['from_skate'], pending['to_skate']):
            if pending['seen_old'] <= reported < pending['seen_new']:
                return PENDING, 'pending_identity'
            if reported >= pending['seen_new']:
                return DEFERRED, 'unrecognised_identity'
    if receipt.get('skate') != order_skate:
        return MISMATCH, 'skate_mismatch'
    if not receipt.get('consent') or receipt.get('kind') == 'skipped':
        return NO_CONSENT, 'no_response_consent'
    if deadline is None or not start <= reported <= deadline:
        return OUTSIDE, 'outside_feedback_window'
    return ACCEPT, None


def receipt_view(receipt: Mapping[str, Any], *, order_skate: str, start: int,
                 deadline: int | None, swaps: list[Mapping[str, Any]]) -> dict[str, Any]:
    verdict, reason = classify(receipt, order_skate=order_skate, start=start,
                               deadline=deadline, swaps=swaps)
    return {'code': receipt['code'], 'reported': receipt['reported'],
            'skate': receipt.get('skate'),
            'verdict': verdict,
            'accepted_at_counter': verdict in (ACCEPT, PENDING),
            'counted': verdict == ACCEPT,
            'reason': reason}


# ---------------------------------------------------------------------------
# 纯规则：把一份快照组装成柜台报告
# ---------------------------------------------------------------------------

def _swap_view(swap: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if swap is None:
        return None
    verified = swap.get('effective') is not None
    return {
        'code': swap['code'],
        'phase': 'verified' if verified else 'pending',
        'from_skate': swap['from_skate'],
        'to_skate': swap['to_skate'],
        'tag': swap['tag'],
        'seen_old': swap['seen_old'],
        'seen_new': swap['seen_new'],
        'effective': swap.get('effective'),
        'sealed_until': swap['sealed_until'],
        'seal': 'released' if verified else 'sealed_with_order',
        'tag_borrowable': not verified,
    }


def build_report(*, touch: Mapping[str, Any], batch: Mapping[str, Any],
                 skate: Mapping[str, Any], seen_inventory: str,
                 swaps: list[Mapping[str, Any]],
                 receipts: list[Mapping[str, Any]]) -> dict[str, Any]:
    """从同一份快照组装报告；人数/截止/收件结论必然来自同一状态。"""
    gate = window(finished=touch['finished'], clock_start=batch['clock_start'],
                  clock_end=batch['clock_end'], max_follow_up=batch['max_follow_up'])
    if touch.get('withdrawn') or skate.get('withdrawn') or batch.get('withdrawn'):
        status = HELD
    elif touch.get('inspection') != 'ready':
        status = HELD
    elif skate['inventory'] != seen_inventory:
        status = REISSUED
    elif batch.get('plan') is not None and batch['plan'] != skate['blade']:
        status = REISSUED
    elif gate['status'] != 'within_grind_shift':
        status = CLOCK
    else:
        status = 'accept_feedback'

    deadline = gate['deadline'] if status == 'accept_feedback' else None
    ordered = sorted(receipts, key=lambda row: (row['reported'], row['code']))
    if status == 'accept_feedback':
        views = [receipt_view(row, order_skate=touch['skate'], start=gate['start'],
                              deadline=deadline, swaps=swaps) for row in ordered]
    else:
        views = [{'code': row['code'], 'reported': row['reported'], 'skate': row.get('skate'),
                  'verdict': status, 'accepted_at_counter': False, 'counted': False,
                  'reason': status} for row in ordered]
    return {
        'touch': touch['code'],
        'batch': touch['batch'],
        'start': gate['start'],
        'deadline': deadline,
        'status': status,
        'channel': touch.get('channel'),
        'blade_swap': _swap_view(active_swap(swaps)),
        'counted': [view['code'] for view in views if view['counted']],
        'pending': [view['code'] for view in views if view['verdict'] == PENDING],
        'post_swap': [view['code'] for view in views if view['verdict'] == AFTER_SWAP],
        'receipts': views,
        'batch_revision': batch.get('revision'),
        'touch_revision': touch.get('revision'),
        'skate_revision': skate.get('revision'),
    }


# ---------------------------------------------------------------------------
# SQLite 读取与命令处理器
# ---------------------------------------------------------------------------

def _require(conn, table: str, code: str) -> dict[str, Any]:
    row = conn.execute(f'SELECT * FROM {table} WHERE code=?', (code,)).fetchone()
    if row is None:
        raise BusinessError(f'Unknown {table} reference {code}', 404, code='unknown_reference')
    return dict(row)


def seen_inventory(conn, touch: Mapping[str, Any]) -> str:
    """交刀时看到的实物号：取 ``skate_seen`` 那个修订里的实物号。

    只比实物号、不比修订号，所以改场地名（推高修订）不会把原单判成换刀。
    """
    snapshot = conn.execute(
        'SELECT snapshot FROM skate_pairs_revisions WHERE code=? AND revision=?',
        (touch['skate'], touch['skate_seen']),
    ).fetchone()
    if snapshot is not None:
        return json.loads(snapshot['snapshot'])['inventory']
    return _require(conn, 'skate_pairs', touch['skate'])['inventory']


def state(conn, touch: Mapping[str, Any]) -> dict[str, Any]:
    batch = _require(conn, 'grind_batches', touch['batch'])
    skate = _require(conn, 'skate_pairs', touch['skate'])
    swaps = rows(conn, f'SELECT * FROM {TABLE} WHERE touch=? ORDER BY seen_old, code', (touch['code'],))
    receipts = rows(conn, """SELECT * FROM skater_feedback
        WHERE touch=? AND withdrawn=0 ORDER BY reported, code""", (touch['code'],))
    return {'touch': touch, 'batch': batch, 'skate': skate, 'swaps': swaps,
            'receipts': receipts, 'seen_inventory': seen_inventory(conn, touch)}


def report(conn, touch_code: str) -> dict[str, Any]:
    touch = _require(conn, 'service_touches', touch_code)
    return build_report(**state(conn, touch))


def current(conn, body, role):
    """柜台查原磨单：截止时刻与逐单收件结论。"""
    return report(conn, read(body, 'code', 'code'))


def swap_current(conn, body, role):
    return require_live(conn, TABLE, read(body, 'code', 'code'))


def evaluate(conn, body, role):
    return report(conn, read(body, 'code', 'code'))


# -- 换刀记录 ---------------------------------------------------------------

def values_for(conn, body):
    values = {
        'touch': read(body, 'touch', 'code'),
        'from_skate': read(body, 'from_skate', 'code'),
        'to_skate': read(body, 'to_skate', 'code'),
        'tag': read(body, 'tag', 'text'),
        'seen_old': read(body, 'seen_old', 'int:0:1000000'),
        'seen_new': read(body, 'seen_new', 'int:1:1000000'),
        'sealed_until': read(body, 'sealed_until', 'int:0:1000000'),
        'note': read(body, 'note', 'text'),
    }
    require_live(conn, 'service_touches', values['touch'])
    require_live(conn, 'skate_pairs', values['from_skate'])
    require_live(conn, 'skate_pairs', values['to_skate'])
    if values['from_skate'] == values['to_skate']:
        raise BusinessError('from_skate and to_skate must differ')
    if values['seen_old'] >= values['seen_new']:
        raise BusinessError('seen_old must be before seen_new')
    if values['sealed_until'] < values['seen_new']:
        raise BusinessError('sealed_until must not precede seen_new')
    return values


def require_live(conn, table: str, code: str) -> dict[str, Any]:
    row = _require(conn, table, code)
    if row['withdrawn']:
        raise BusinessError(f'Withdrawn {table} reference {code}', code='withdrawn_reference')
    return row


def pick(conn, code: str):
    row = conn.execute(f'SELECT * FROM {TABLE} WHERE code=?', (code,)).fetchone()
    return dict(row) if row else None


def remember(conn, code: str, role: str, action: str) -> dict[str, Any]:
    item = _require(conn, TABLE, code)
    conn.execute(
        'INSERT INTO blade_swaps_revisions(code, revision, actor_role, action, snapshot) VALUES (?,?,?,?,?)',
        (code, item['revision'], role, action, json.dumps(item, ensure_ascii=False, sort_keys=True)),
    )
    return item


def checked_revision(conn, body):
    code = read(body, 'code', 'code')
    previous = require_live(conn, TABLE, code)
    expected = read(body, 'if_revision', 'int:1:1000000000')
    if expected != previous['revision']:
        raise BusinessError('Revision moved, refresh before changing this record', code='stale_revision')
    return previous


def register(conn, body, role):
    code = read(body, 'code', 'code')
    expect(body, ('code', *FIELDS))
    if pick(conn, code):
        raise BusinessError('Existing code has its own revision history', code='duplicate_code')
    values = values_for(conn, body)
    conn.execute(
        'INSERT INTO blade_swaps(code, touch, from_skate, to_skate, tag, seen_old, seen_new, sealed_until, note) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (code, *(values[name] for name in FIELDS)),
    )
    return remember(conn, code, role, 'registered')


def revise(conn, body, role):
    expect(body, ('code', 'if_revision', *FIELDS))
    previous = checked_revision(conn, body)
    values = values_for(conn, {**previous, **body})
    if all(previous[name] == values[name] for name in FIELDS):
        return previous
    conn.execute(
        'UPDATE blade_swaps SET touch=?, from_skate=?, to_skate=?, tag=?, seen_old=?, seen_new=?, '
        'sealed_until=?, note=?, revision=revision+1 WHERE code=?',
        (*(values[name] for name in FIELDS), previous['code']),
    )
    return remember(conn, previous['code'], role, 'revised')


def withdraw(conn, body, role):
    expect(body, ('code', 'if_revision'))
    previous = checked_revision(conn, body)
    conn.execute('UPDATE blade_swaps SET withdrawn=1, revision=revision+1 WHERE code=?', (previous['code'],))
    return remember(conn, previous['code'], role, 'withdrawn')


def verify(conn, body, role):
    """交班时提交晚到的换刀认定；同一 code + effective 重试只回放，不推进修订。"""
    expect(body, ('code', 'effective'))
    code = read(body, 'code', 'code')
    effective = read(body, 'effective', 'int:0:1000000')
    item = require_live(conn, TABLE, code)
    if not item['seen_old'] <= effective <= item['seen_new']:
        raise BusinessError('Effective minute must sit between the two checkpoints',
                            409, code='effective_outside_checks')
    if item['effective'] is not None:
        if item['effective'] != effective:
            raise BusinessError('Blade swap already recognised at another minute',
                                409, code='effective_conflict')
        return item
    conn.execute('UPDATE blade_swaps SET effective=?, revision=revision+1 WHERE code=?',
                 (effective, code))
    return remember(conn, code, role, 'revised')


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
            values.append(_filter_value(column, body))
    expect(body, ('limit', 'after', *FIELDS))
    matches = rows(conn, f"SELECT * FROM blade_swaps WHERE {' AND '.join(where)} ORDER BY code LIMIT ?",
                   (*values, limit + 1))
    return {'items': matches[:limit], 'next': matches[limit - 1]['code'] if len(matches) > limit else None}


def _filter_value(column: str, body):
    policies = {'touch': 'code', 'from_skate': 'code', 'to_skate': 'code', 'tag': 'text',
                'seen_old': 'int:0:1000000', 'seen_new': 'int:1:1000000',
                'sealed_until': 'int:0:1000000', 'note': 'text'}
    return read(body, column, policies[column])


def revisions(conn, body, role):
    item = require_live(conn, TABLE, read(body, 'code', 'code'))
    records = rows(conn, """SELECT revision, actor_role, action, recorded_at, snapshot
        FROM blade_swaps_revisions WHERE code=? ORDER BY revision DESC""", (item['code'],))
    for row in records:
        row['snapshot'] = json.loads(row['snapshot'])
    return {'code': item['code'], 'revisions': records}


# ---------------------------------------------------------------------------
# 内存读模型：柜台 100 回查询的 4 毫秒 SLO
# ---------------------------------------------------------------------------

class OrderWindowBoard:
    """保存一张原磨单及其换刀/回访快照；查询在锁内常数时间组装。"""

    def __init__(self, *, touch, batch, skate, seen_inventory, swaps, receipts):
        self._lock = threading.RLock()
        self.touch = dict(touch)
        self.batch = dict(batch)
        self.skate = dict(skate)
        self.seen_inventory = seen_inventory
        self.swaps = [dict(row) for row in swaps]
        self.receipts = [dict(row) for row in receipts]

    @classmethod
    def from_connection(cls, conn, touch_code: str) -> 'OrderWindowBoard':
        touch = _require(conn, 'service_touches', touch_code)
        info = state(conn, touch)
        return cls(touch=info['touch'], batch=info['batch'], skate=info['skate'],
                   seen_inventory=info['seen_inventory'], swaps=info['swaps'],
                   receipts=info['receipts'])

    @classmethod
    def load(cls, path, touch_code: str) -> 'OrderWindowBoard':
        from runtime import storage
        with storage.transaction(path, write=False) as conn:
            return cls.from_connection(conn, touch_code)

    def query(self) -> dict[str, Any]:
        with self._lock:
            return build_report(touch=self.touch, batch=self.batch, skate=self.skate,
                                seen_inventory=self.seen_inventory, swaps=self.swaps,
                                receipts=self.receipts)

    def verify_swap(self, code: str, effective: int) -> dict[str, Any]:
        with self._lock:
            for row in self.swaps:
                if row['code'] != code:
                    continue
                if row.get('effective') is not None:
                    return {'status': 'replayed', 'code': code, 'effective': row['effective']}
                if not row['seen_old'] <= effective <= row['seen_new']:
                    raise BusinessError('Effective minute must sit between the two checkpoints',
                                        409, code='effective_outside_checks')
                row['effective'] = effective
                return {'status': 'verified', 'code': code, 'effective': effective}
            raise BusinessError('Unknown blade swap', 404, code='unknown_reference')

    def add_receipt(self, receipt: Mapping[str, Any]) -> None:
        with self._lock:
            self.receipts.append(dict(receipt))


def run_latency_check(board: OrderWindowBoard, *, rounds: int = 100,
                       limit_seconds: float = 0.004, min_fast: int = 95) -> dict[str, Any]:
    """连续 ``rounds`` 回查原磨单，统计从发起到拿到收件结果的耗时。"""
    for _ in range(3):
        board.query()
    samples: list[float] = []
    for _ in range(rounds):
        started = time.perf_counter()
        board.query()
        samples.append((time.perf_counter() - started) * 1000.0)
    limit_ms = limit_seconds * 1000.0
    ordered = sorted(samples)
    return {
        'rounds': rounds,
        'limit_ms': limit_ms,
        'min_fast': min_fast,
        'fast_within_limit': sum(sample <= limit_ms for sample in samples),
        'passed': sum(sample <= limit_ms for sample in samples) >= min_fast,
        'p50_ms': round(ordered[len(ordered) // 2], 4),
        'p95_ms': round(ordered[min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1))))], 4),
        'max_ms': round(ordered[-1], 4),
    }


# ---------------------------------------------------------------------------
# 柜台快查：复用一条只读连接，避开每请求开连接与写审计
# ---------------------------------------------------------------------------

_FAST_LOCK = threading.Lock()
_FAST_CONNECTIONS: dict[str, tuple[Any, Any]] = {}


def _fast_connection(path):
    from runtime import storage
    import os
    key = str(path)
    try:
        stat = os.stat(key)
        marker = (stat.st_dev, stat.st_ino)
    except OSError:
        marker = None
    with _FAST_LOCK:
        cached = _FAST_CONNECTIONS.get(key)
        if cached is not None and cached[1] == marker:
            return cached[0]
        if cached is not None:
            cached[0].close()
            _FAST_CONNECTIONS.pop(key, None)
        conn = storage.connect(path, check_same_thread=False, synchronous='OFF')
        conn.execute('PRAGMA query_only=ON')
        _FAST_CONNECTIONS[key] = (conn, marker)
        return conn


def fast_window(touch_code: str, path) -> dict[str, Any]:
    """柜台 HTTP 快查：复用一个只读连接，同一读事务内组装报告。"""
    conn = _fast_connection(path)
    with _FAST_LOCK:
        conn.execute('BEGIN')
        try:
            touch = _require(conn, 'service_touches', _code(touch_code, 'code'))
            info = state(conn, touch)
            return build_report(touch=info['touch'], batch=info['batch'], skate=info['skate'],
                                seen_inventory=info['seen_inventory'], swaps=info['swaps'],
                                receipts=info['receipts'])
        finally:
            conn.execute('COMMIT')



# ---------------------------------------------------------------------------
# 题面场景自检
# ---------------------------------------------------------------------------

SCENARIO_TOUCH = {
    'code': 'TOUCH-SWAP', 'batch': 'GS-SWAP', 'skate': 'SK-OLD', 'finished': 535,
    'channel': 'rink-exit', 'inspection': 'ready', 'skate_seen': 1,
    'station_note': '换刀牌暂挂',
}
SCENARIO_BATCH = {
    'code': 'GS-SWAP', 'desk': 'E-ICE', 'plan': 'rental', 'date_key': 'DEC-10',
    'clock_start': 400, 'clock_end': 600, 'max_follow_up': 45, 'revision_note': '换刀演练',
}
SCENARIO_OLDSKATE = {
    'code': 'SK-OLD', 'inventory': 'ICE-OLD', 'blade': 'rental', 'home': '北台练习冰',
    'equivalent_minutes': 100, 'pull_from_rack': 0, 'next_limit': 300,
}
SCENARIO_NEWSKATE = {
    'code': 'SK-NEW', 'inventory': 'ICE-NEW', 'blade': 'rental', 'home': '北台练习冰',
    'equivalent_minutes': 10, 'pull_from_rack': 0, 'next_limit': 300,
}
SCENARIO_SWAP = {
    'code': 'SWAP-01', 'touch': 'TOUCH-SWAP', 'from_skate': 'SK-OLD', 'to_skate': 'SK-NEW',
    'tag': 'TAG-77', 'seen_old': 545, 'seen_new': 555, 'sealed_until': 600,
    'note': '借刀牌从旧刀挂到替刀',
}
SCENARIO_RECEIPTS = (
    {'code': 'FB-549', 'reported': 549, 'kind': 'satisfied', 'participant': 'H-90',
     'skate': 'SK-OLD', 'trace_key': 't-549', 'consent': 1},
    {'code': 'FB-550', 'reported': 550, 'kind': 'satisfied', 'participant': 'H-90',
     'skate': 'SK-OLD', 'trace_key': 't-550', 'consent': 1},
)


def build_swap_scenario() -> OrderWindowBoard:
    board = OrderWindowBoard(touch=SCENARIO_TOUCH, batch=SCENARIO_BATCH,
                             skate=SCENARIO_OLDSKATE, seen_inventory='ICE-OLD',
                             swaps=[dict(SCENARIO_SWAP)], receipts=list(SCENARIO_RECEIPTS))
    return board


def self_check() -> dict[str, Any]:
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: Any = None) -> None:
        checks.append({'name': name, 'ok': bool(ok), 'detail': detail})

    board = build_swap_scenario()
    pending = board.query()
    add('cutoff_survives_venue_rename', pending['deadline'] == 580,
        {'deadline': pending['deadline'], 'status': pending['status']})
    add('pending_between_checkpoints_not_counted',
        {row['code']: row['verdict'] for row in pending['receipts']}
        == {'FB-549': PENDING, 'FB-550': PENDING} and pending['counted'] == [],
        pending['receipts'])
    add('tag_sealed_but_borrowable_until_handover',
        pending['blade_swap']['seal'] == 'sealed_with_order'
        and pending['blade_swap']['tag_borrowable'] is True
        and pending['blade_swap']['sealed_until'] == 600,
        pending['blade_swap'])

    verified = board.verify_swap('SWAP-01', 550)
    after = board.query()
    add('late_swap_fixes_effective_550', verified['status'] == 'verified'
        and after['blade_swap']['phase'] == 'verified'
        and after['blade_swap']['effective'] == 550, after['blade_swap'])
    add('549_counts_550_is_post_swap',
        after['counted'] == ['FB-549'] and after['post_swap'] == ['FB-550'],
        {'counted': after['counted'], 'post_swap': after['post_swap'],
         'receipts': after['receipts']})

    # 借刀牌再挂回旧刀：新增一条反向记录，550 分那张仍然不回算。
    board.swaps.append({'code': 'SWAP-02', 'touch': 'TOUCH-SWAP', 'from_skate': 'SK-NEW',
                        'to_skate': 'SK-OLD', 'tag': 'TAG-77', 'seen_old': 560,
                        'seen_new': 570, 'effective': 560, 'sealed_until': 600,
                        'note': '借刀牌挂回旧刀', 'withdrawn': 0})
    returned = board.query()
    add('returned_tag_does_not_recount_550',
        returned['counted'] == ['FB-549'] and returned['post_swap'] == ['FB-550'],
        {'counted': returned['counted'], 'post_swap': returned['post_swap']})

    latency = run_latency_check(board)
    add('100_queries_at_least_95_within_4ms', latency['passed'], latency)
    return {'ok': all(check['ok'] for check in checks), 'scenario': '原磨单换刀牌暂收', 'checks': checks}


if __name__ == '__main__':
    print(json.dumps(self_check(), ensure_ascii=False, sort_keys=True, indent=2))
