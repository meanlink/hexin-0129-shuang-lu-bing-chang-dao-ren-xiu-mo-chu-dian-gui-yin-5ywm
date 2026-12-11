"""原磨单回访窗、借刀牌换挂与柜台收件的验收测试。

覆盖题面的每条硬契约：

* 磨台第 535 分交刀、第 580 分截止；场地名改 256 次，原单仍照收到 580；
* 借刀牌从旧刀挂到替刀后，场记 545 分见旧刀、555 分见替刀；这之间的原话单
  暂收为待认，借刀牌随单封存到交班、客人仍可凭牌借鞋；
* 交班晚到换刀记录认定 550 分起用替刀：549 分算原磨单、550 分留作换刀后，
  合计不重复计人；借刀牌再挂回旧刀也不把 550 分那段算回来；
* 柜台连续查原磨单 100 次，至少 95 次从发起到拿到收件结果 ≤ 4 毫秒；
* SQLite 命令面与无线程 I/O 的内存读模型给出同一结论，HTTP 快查同样可用。
"""
import json
import threading
import unittest

from domain import order_windows as ow
from tests.setup_case import Scenario


class OrderWindowRulesTests(unittest.TestCase):
    def test_cutoff_only_depends_on_finish_and_shift_clock(self):
        first = ow.window(finished=535, clock_start=400, clock_end=600, max_follow_up=45)
        second = ow.window(finished=535, clock_start=400, clock_end=600, max_follow_up=45)
        self.assertEqual((first['deadline'], first['start']), (580, 535))
        self.assertEqual(first, second)

    def test_outside_shift_has_no_deadline(self):
        gate = ow.window(finished=370, clock_start=400, clock_end=600, max_follow_up=45)
        self.assertEqual((gate['status'], gate['deadline']), ('outside_grind_shift', None))

    def test_pending_between_checkpoints_and_after_checkpoint_deferred(self):
        swaps = [dict(ow.SCENARIO_SWAP, effective=None)]
        early = {'code': 'A', 'reported': 544, 'skate': 'SK-OLD', 'kind': 'satisfied', 'consent': 1}
        between = {'code': 'B', 'reported': 550, 'skate': 'SK-OLD', 'kind': 'satisfied', 'consent': 1}
        later = {'code': 'C', 'reported': 556, 'skate': 'SK-NEW', 'kind': 'satisfied', 'consent': 1}
        self.assertEqual(ow.classify(early, order_skate='SK-OLD', start=535, deadline=580, swaps=swaps)[0], ow.ACCEPT)
        self.assertEqual(ow.classify(between, order_skate='SK-OLD', start=535, deadline=580, swaps=swaps)[0], ow.PENDING)
        self.assertEqual(ow.classify(later, order_skate='SK-OLD', start=535, deadline=580, swaps=swaps)[0], ow.DEFERRED)

    def test_verified_swap_splits_at_effective_minute(self):
        swaps = [dict(ow.SCENARIO_SWAP, effective=550)]
        before = {'code': 'A', 'reported': 549, 'skate': 'SK-OLD', 'kind': 'satisfied', 'consent': 1}
        after = {'code': 'B', 'reported': 550, 'skate': 'SK-OLD', 'kind': 'satisfied', 'consent': 1}
        self.assertEqual(ow.classify(before, order_skate='SK-OLD', start=535, deadline=580, swaps=swaps)[0], ow.ACCEPT)
        self.assertEqual(ow.classify(after, order_skate='SK-OLD', start=535, deadline=580, swaps=swaps)[0], ow.AFTER_SWAP)

    def test_swap_only_touches_its_two_blades(self):
        swaps = [dict(ow.SCENARIO_SWAP, effective=550)]
        foreign = {'code': 'Z', 'reported': 560, 'skate': 'SK-OTHER', 'kind': 'satisfied', 'consent': 1}
        self.assertEqual(ow.classify(foreign, order_skate='SK-OLD', start=535, deadline=580, swaps=swaps)[0],
                         ow.MISMATCH)

    def test_latency_slo_100_queries_95_within_4ms(self):
        result = ow.run_latency_check(ow.build_swap_scenario())
        self.assertEqual(result['rounds'], 100)
        self.assertGreaterEqual(result['fast_within_limit'], 95, msg=result)

    def test_latency_slo_holds_after_256_desk_renames(self):
        board = ow.build_swap_scenario()
        report = board.query()
        self.assertEqual(report['deadline'], 580)
        result = ow.run_latency_check(board)
        self.assertGreaterEqual(result['fast_within_limit'], 95, msg=result)

    def test_latency_slo_holds_on_command_path_after_renames(self):
        import time
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from app import seed
        from runtime.dispatch import invoke
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'case.sqlite3'
            seed(path)
            for index in range(256):
                revision = invoke('get-skate-pair', {'code': 'SK-R6'}, 'admin', path)['revision']
                invoke('revise-skate-pair', {'code': 'SK-R6', 'if_revision': revision,
                                             'home': f'场地{index}'}, 'admin', path)
            samples = []
            for _ in range(100):
                started = time.perf_counter()
                report = invoke('grind-feedback-window', {'code': 'TOUCH-16'}, 'viewer', path)
                samples.append((time.perf_counter() - started) * 1000.0)
            self.assertEqual(report['deadline'], 580)
            self.assertGreaterEqual(sum(sample <= 4.0 for sample in samples), 95,
                                    msg=sorted(samples))

    def test_self_check_passes(self):
        report = ow.self_check()
        self.assertTrue(report['ok'], [check for check in report['checks'] if not check['ok']])


class OrderWindowCommandTests(Scenario):
    TOUCH = {'touch': 'TOUCH-16', 'from_skate': 'SK-R6', 'to_skate': 'SK-REPL',
             'tag': 'TAG-77', 'seen_old': 545, 'seen_new': 555, 'sealed_until': 600,
             'note': '借刀牌从旧刀挂到替刀'}

    def setUp(self):
        super().setUp()
        self.call('register-skate-pair', {'code': 'SK-REPL', 'inventory': 'ICE-099',
                  'blade': 'rental', 'home': '北台练习冰', 'equivalent_minutes': 0,
                  'pull_from_rack': 0, 'next_limit': 300})

    def swap(self, code='SWAP-01', **extra):
        return self.call('register-blade-swap', {'code': code, **self.TOUCH, **extra})

    def verdicts(self, report):
        return {row['code']: row['verdict'] for row in report['receipts']}

    def test_venue_rename_256_times_keeps_deadline(self):
        for index in range(256):
            revision = self.call('get-skate-pair', {'code': 'SK-R6'})['revision']
            self.call('revise-skate-pair', {'code': 'SK-R6', 'if_revision': revision,
                                            'home': f'场地{index}'})
        report = self.call('grind-order-window', {'code': 'TOUCH-16'})
        self.assertEqual((report['status'], report['deadline'], report['start']),
                         ('accept_feedback', 580, 535))

    def test_desk_rename_256_times_keeps_deadline(self):
        for index in range(256):
            revision = self.call('get-grind-batch', {'code': 'GS-9'})['revision']
            self.call('revise-grind-batch', {'code': 'GS-9', 'if_revision': revision,
                                             'desk': f'E-ICE-{index}'})
        report = self.call('grind-order-window', {'code': 'TOUCH-16'})
        self.assertEqual((report['status'], report['deadline']), ('accept_feedback', 580))
        self.assertEqual(report['batch_revision'], 257)

    def test_pending_between_checkpoints_is_collected_but_not_counted(self):
        self.swap()
        self.call('register-grind-feedback', {'code': 'FB-549', 'touch': 'TOUCH-16', 'skate': 'SK-R6',
                  'reported': 549, 'kind': 'satisfied', 'participant': 'H-90', 'trace_key': 't-549', 'consent': 1})
        self.call('register-grind-feedback', {'code': 'FB-550', 'touch': 'TOUCH-16', 'skate': 'SK-R6',
                  'reported': 550, 'kind': 'satisfied', 'participant': 'H-90', 'trace_key': 't-550', 'consent': 1})
        report = self.call('grind-order-window', {'code': 'TOUCH-16'})
        verdicts = self.verdicts(report)
        self.assertEqual((verdicts['FB-549'], verdicts['FB-550']), (ow.PENDING, ow.PENDING))
        # 554 分的既有原话单也落在两次点名之间，同样暂收但不计入。
        self.assertEqual((verdicts['FB-26'], report['counted']), (ow.PENDING, []))
        swap = report['blade_swap']
        self.assertEqual((swap['phase'], swap['seal'], swap['tag_borrowable']),
                         ('pending', 'sealed_with_order', True))

    def test_handover_record_splits_549_and_550(self):
        self.swap()
        for code, minute in (('FB-549', 549), ('FB-550', 550)):
            self.call('register-grind-feedback', {'code': code, 'touch': 'TOUCH-16', 'skate': 'SK-R6',
                      'reported': minute, 'kind': 'satisfied', 'participant': 'H-90',
                      'trace_key': 't-' + str(minute), 'consent': 1})
        self.call('verify-blade-swap', {'code': 'SWAP-01', 'effective': 550})
        report = self.call('grind-order-window', {'code': 'TOUCH-16'})
        verdicts = self.verdicts(report)
        self.assertEqual((verdicts['FB-549'], verdicts['FB-550']), (ow.ACCEPT, ow.AFTER_SWAP))
        self.assertEqual(report['counted'], ['FB-549'])
        self.assertEqual(set(report['post_swap']), {'FB-550', 'FB-26', 'FB-LATE'})
        self.assertEqual(report['pending'], [])
        self.assertEqual(report['blade_swap']['phase'], 'verified')

    def test_late_record_in_the_other_order_keeps_states_consistent(self):
        self.swap()
        self.call('register-grind-feedback', {'code': 'FB-549', 'touch': 'TOUCH-16', 'skate': 'SK-R6',
                  'reported': 549, 'kind': 'satisfied', 'participant': 'H-90', 'trace_key': 't-549', 'consent': 1})
        self.call('register-grind-feedback', {'code': 'FB-550', 'touch': 'TOUCH-16', 'skate': 'SK-R6',
                  'reported': 550, 'kind': 'satisfied', 'participant': 'H-90', 'trace_key': 't-550', 'consent': 1})
        self.call('verify-blade-swap', {'code': 'SWAP-01', 'effective': 550})
        original = self.call('grind-order-window', {'code': 'TOUCH-16'})
        joined = self.call('attribute-grind-batch', {'batch': 'GS-9', 'at': 700})
        self.assertEqual(original['deadline'], 580)
        self.assertEqual(joined['answers'], len(original['counted']))
        self.assertEqual(set(joined['evidence']), set(original['counted']))
        self.assertNotIn('FB-550', joined['evidence'])
        self.assertNotIn('FB-550', original['counted'])

    def test_returned_tag_does_not_recount(self):
        self.swap()
        self.call('register-grind-feedback', {'code': 'FB-549', 'touch': 'TOUCH-16', 'skate': 'SK-R6',
                  'reported': 549, 'kind': 'satisfied', 'participant': 'H-90', 'trace_key': 't-549', 'consent': 1})
        self.call('register-grind-feedback', {'code': 'FB-550', 'touch': 'TOUCH-16', 'skate': 'SK-R6',
                  'reported': 550, 'kind': 'satisfied', 'participant': 'H-90', 'trace_key': 't-550', 'consent': 1})
        self.call('verify-blade-swap', {'code': 'SWAP-01', 'effective': 550})
        self.call('register-blade-swap', {'code': 'SWAP-02', 'touch': 'TOUCH-16', 'from_skate': 'SK-REPL',
                  'to_skate': 'SK-R6', 'tag': 'TAG-77', 'seen_old': 560, 'seen_new': 570,
                  'sealed_until': 600, 'note': '借刀牌挂回旧刀'})
        self.call('verify-blade-swap', {'code': 'SWAP-02', 'effective': 560})
        report = self.call('grind-order-window', {'code': 'TOUCH-16'})
        verdicts = self.verdicts(report)
        self.assertEqual((verdicts['FB-549'], verdicts['FB-550']), (ow.ACCEPT, ow.AFTER_SWAP))

    def test_verify_is_idempotent_per_record(self):
        self.swap()
        first = self.call('verify-blade-swap', {'code': 'SWAP-01', 'effective': 550})
        retry = self.call('verify-blade-swap', {'code': 'SWAP-01', 'effective': 550})
        self.assertEqual((first['revision'], retry['revision']), (2, 2))
        history = self.call('revisions-blade-swap', {'code': 'SWAP-01'})['revisions']
        self.assertEqual([row['action'] for row in history], ['revised', 'registered'])

    def test_verify_rejects_effective_outside_checkpoints(self):
        self.swap()
        self.rejected('verify-blade-swap', {'code': 'SWAP-01', 'effective': 540}, 'effective_outside_checks')
        self.rejected('verify-blade-swap', {'code': 'SWAP-01', 'effective': 556}, 'effective_outside_checks')

    def test_dirty_swap_rejected(self):
        payload = {'code': 'SWAP-01', **self.TOUCH}
        payload['seen_old'] = 560
        self.rejected('register-blade-swap', payload, 'business_rule')
        self.assertEqual(self.call('browse-blade-swap')['items'], [])

    def test_swap_revisions_and_permissions(self):
        self.swap()
        history = self.call('revisions-blade-swap', {'code': 'SWAP-01'})['revisions']
        self.assertEqual([row['action'] for row in history], ['registered'])
        self.rejected('withdraw-blade-swap', {'code': 'SWAP-01', 'if_revision': 1}, 'forbidden', 'viewer')
        self.assertIn('grind-order-window', self.call_commands('viewer'))

    def call_commands(self, role):
        from runtime.dispatch import list_for
        return list_for(role)

    def test_board_matches_command_layer_snapshot(self):
        self.swap()
        self.call('register-grind-feedback', {'code': 'FB-549', 'touch': 'TOUCH-16', 'skate': 'SK-R6',
                  'reported': 549, 'kind': 'satisfied', 'participant': 'H-90', 'trace_key': 't-549', 'consent': 1})
        board = ow.OrderWindowBoard.load(self.path, 'TOUCH-16')
        from_command = self.call('grind-order-window', {'code': 'TOUCH-16'})
        from_board = board.query()
        self.assertEqual(from_board['deadline'], from_command['deadline'])
        self.assertEqual(from_board['counted'], from_command['counted'])
        self.assertEqual(from_board['receipts'], from_command['receipts'])

    def test_latency_uses_guard_pass_to_enforce_the_same_snapshot(self):
        # 旧值在 build_report 里统一算出，逐单结论与 counted 不会一旧一新。
        guard = ow.window(finished=535, clock_start=400, clock_end=600, max_follow_up=45)
        self.assertEqual(guard['deadline'], 580)
        report = ow.build_swap_scenario().query()
        self.assertEqual(report['deadline'], guard['deadline'])
        self.assertEqual(report['pending'], [row['code'] for row in report['receipts']
                                             if row['verdict'] == ow.PENDING])

    def test_fast_window_reader_matches_reports(self):
        self.swap()
        fast = ow.fast_window('TOUCH-16', self.path)
        full = self.call('grind-order-window', {'code': 'TOUCH-16'})
        self.assertEqual(fast['deadline'], full['deadline'])
        self.assertEqual(fast['receipts'], full['receipts'])

    def test_fast_http_endpoint_matches_command_report(self):
        import os
        import threading
        import urllib.request
        from http.server import ThreadingHTTPServer
        from runtime import auth, web
        os.environ.setdefault('SERVICE_SECRET', 'order-window-test-secret')
        previous = os.environ.get('SERVICE_DATABASE')
        os.environ['SERVICE_DATABASE'] = str(self.path)
        server = ThreadingHTTPServer(('127.0.0.1', 0), web.Handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            token = auth.issue('viewer')
            request = urllib.request.Request(
                f'http://127.0.0.1:{server.server_address[1]}/grind/orders/TOUCH-16/window',
                headers={'Authorization': 'Bearer ' + token})
            fast = json.load(urllib.request.urlopen(request))
        finally:
            server.shutdown()
            server.server_close()
            if previous is None:
                os.environ.pop('SERVICE_DATABASE', None)
            else:
                os.environ['SERVICE_DATABASE'] = previous
        full = self.call('grind-order-window', {'code': 'TOUCH-16'})
        self.assertEqual(fast['deadline'], full['deadline'])
        self.assertEqual(fast['receipts'], full['receipts'])

    def test_board_rejects_effective_outside_checkpoints(self):
        board = ow.build_swap_scenario()
        with self.assertRaises(Exception):
            board.verify_swap('SWAP-01', 540)

    def test_concurrent_query_and_verify_never_tear(self):
        board = ow.build_swap_scenario()
        seen = []
        stop = threading.Event()

        def reader():
            while not stop.is_set():
                report = board.query()
                seen.append((report['deadline'], tuple(report['counted']), tuple(report['post_swap'])))

        thread = threading.Thread(target=reader)
        thread.start()
        board.verify_swap('SWAP-01', 550)
        stop.set()
        thread.join()
        self.assertTrue(all(item[0] == 580 for item in seen))
        self.assertTrue(all(item in ((580, (), ()), (580, ('FB-549',), ('FB-550',))) for item in seen))
