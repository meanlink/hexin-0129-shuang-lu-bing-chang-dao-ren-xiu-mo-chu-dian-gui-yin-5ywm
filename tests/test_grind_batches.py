"""修磨台批次的持久状态、脏输入及在线操作。"""
from tests.setup_case import Scenario


class GrindBatchesTests(Scenario):
    def test_seed_does_not_replace_live_revision(self):
        from app import seed
        self.call('withdraw-grind-batch', {'code': 'GS-9', 'if_revision': 1})
        seed(self.path)
        record = self.call('get-grind-batch', {'code': 'GS-9'})
        self.assertEqual((record['revision'], record['withdrawn']), (2, 1))

    def test_dirty_key_rejected(self):
        payload = {'code': 'GS-9', 'desk': 'E-ICE', 'plan': 'rental', 'date_key': 'DEC-09', 'clock_start': 400, 'clock_end': 600, 'max_follow_up': 45, 'revision_note': '晚场首磨'}
        payload['code'] = ' bad / internal '
        self.rejected('register-grind-batch', payload, 'invalid_field')
        self.assertEqual(len(self.call('browse-grind-batch')['items']), 1)

    def test_duplicate_code_keeps_original_history(self):
        self.rejected('register-grind-batch', {'code': 'GS-9', 'desk': 'E-ICE', 'plan': 'rental', 'date_key': 'DEC-09', 'clock_start': 400, 'clock_end': 600, 'max_follow_up': 45, 'revision_note': '晚场首磨'}, 'duplicate_code')
        history = self.call('revisions-grind-batch', {'code': 'GS-9'})['revisions']
        self.assertEqual([r['action'] for r in history], ['registered'])
        self.assertEqual(history[0]['snapshot']['code'], 'GS-9')

    def test_old_writer_cannot_replace_current_state(self):
        self.rejected('revise-grind-batch', {'code': 'GS-9', 'if_revision': 2}, 'stale_revision')
        self.assertEqual(self.call('get-grind-batch', {'code': 'GS-9'})['revision'], 1)

    def test_withdrawal_changes_online_list_but_preserves_history(self):
        self.call('withdraw-grind-batch', {'code': 'GS-9', 'if_revision': 1})
        self.assertNotIn('GS-9', [row['code'] for row in self.call('browse-grind-batch')['items']])
        changes = self.call('revisions-grind-batch', {'code': 'GS-9'})['revisions']
        self.assertEqual([(r['revision'], r['snapshot']['withdrawn']) for r in changes], [(2, 1), (1, 0)])

    def test_unknown_filter_is_not_silently_ignored(self):
        self.rejected('browse-grind-batch', {'star_meter': 1}, 'unknown_fields')
        results = self.call('browse-grind-batch', {'desk': 'E-ICE'}, 'viewer')['items']
        self.assertTrue(any(row['code'] == 'GS-9' for row in results))

    def test_reviewer_permissions(self):
        self.rejected('withdraw-grind-batch', {'code': 'GS-9', 'if_revision': 1}, 'forbidden', 'viewer')
        self.assertEqual(self.call('get-grind-batch', {'code': 'GS-9'}, 'viewer')['withdrawn'], 0)

    def test_noop_does_not_advance_revision(self):
        record = self.call('revise-grind-batch', {'code': 'GS-9', 'if_revision': 1})
        self.assertEqual(record['revision'], 1)
        self.assertEqual(len(self.call('revisions-grind-batch', {'code': 'GS-9'})['revisions']), 1)

    def test_close_is_shift_end(self):
        result = self.call('checkout-clock', {'code': 'GS-9', 'finished': 600})
        self.assertEqual(result['through'], 645)

    def test_misfiled_service_clock_returns_no_followup(self):
        result = self.call('checkout-clock', {'code': 'GS-9', 'finished': 370})
        self.assertEqual(result['status'], 'outside_grind_shift')
