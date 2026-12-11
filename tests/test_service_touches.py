"""归还与试滑触点的持久状态、脏输入及在线操作。"""
from tests.setup_case import Scenario


class ServiceTouchesTests(Scenario):
    def test_seed_does_not_replace_live_revision(self):
        from app import seed
        self.call('withdraw-grind-touch', {'code': 'TOUCH-16', 'if_revision': 1})
        seed(self.path)
        record = self.call('get-grind-touch', {'code': 'TOUCH-16'})
        self.assertEqual((record['revision'], record['withdrawn']), (2, 1))

    def test_dirty_key_rejected(self):
        payload = {'code': 'TOUCH-16', 'batch': 'GS-9', 'skate': 'SK-R6', 'finished': 535, 'channel': 'rink-exit', 'inspection': 'ready', 'skate_seen': 1, 'station_note': '夜租换牌记录'}
        payload['code'] = ' bad / internal '
        self.rejected('register-grind-touch', payload, 'invalid_field')
        self.assertEqual(len(self.call('browse-grind-touch')['items']), 1)

    def test_duplicate_code_keeps_original_history(self):
        self.rejected('register-grind-touch', {'code': 'TOUCH-16', 'batch': 'GS-9', 'skate': 'SK-R6', 'finished': 535, 'channel': 'rink-exit', 'inspection': 'ready', 'skate_seen': 1, 'station_note': '夜租换牌记录'}, 'duplicate_code')
        history = self.call('revisions-grind-touch', {'code': 'TOUCH-16'})['revisions']
        self.assertEqual([r['action'] for r in history], ['registered'])
        self.assertEqual(history[0]['snapshot']['code'], 'TOUCH-16')

    def test_old_writer_cannot_replace_current_state(self):
        self.rejected('revise-grind-touch', {'code': 'TOUCH-16', 'if_revision': 2}, 'stale_revision')
        self.assertEqual(self.call('get-grind-touch', {'code': 'TOUCH-16'})['revision'], 1)

    def test_withdrawal_changes_online_list_but_preserves_history(self):
        self.call('withdraw-grind-touch', {'code': 'TOUCH-16', 'if_revision': 1})
        self.assertNotIn('TOUCH-16', [row['code'] for row in self.call('browse-grind-touch')['items']])
        changes = self.call('revisions-grind-touch', {'code': 'TOUCH-16'})['revisions']
        self.assertEqual([(r['revision'], r['snapshot']['withdrawn']) for r in changes], [(2, 1), (1, 0)])

    def test_unknown_filter_is_not_silently_ignored(self):
        self.rejected('browse-grind-touch', {'star_meter': 1}, 'unknown_fields')
        results = self.call('browse-grind-touch', {'batch': 'GS-9'}, 'viewer')['items']
        self.assertTrue(any(row['code'] == 'TOUCH-16' for row in results))

    def test_reviewer_permissions(self):
        self.rejected('withdraw-grind-touch', {'code': 'TOUCH-16', 'if_revision': 1}, 'forbidden', 'viewer')
        self.assertEqual(self.call('get-grind-touch', {'code': 'TOUCH-16'}, 'viewer')['withdrawn'], 0)

    def test_noop_does_not_advance_revision(self):
        record = self.call('revise-grind-touch', {'code': 'TOUCH-16', 'if_revision': 1})
        self.assertEqual(record['revision'], 1)
        self.assertEqual(len(self.call('revisions-grind-touch', {'code': 'TOUCH-16'})['revisions']), 1)

    def test_fitted_replacement_blade_rejects_old_feedback_touch(self):
        self.call('revise-skate-pair',{'code':'SK-R6','if_revision':1,'inventory':'ICE-999'})
        self.assertEqual(self.call('grind-feedback-window',{'code':'TOUCH-16'})['status'],'reissued_skate')

    def test_venue_rename_keeps_followup_deadline(self):
        for index in range(256):
            revision = self.call('get-skate-pair', {'code': 'SK-R6'})['revision']
            self.call('revise-skate-pair', {'code': 'SK-R6', 'if_revision': revision,
                                            'home': f'场地{index}'})
        result = self.call('grind-feedback-window', {'code': 'TOUCH-16'})
        self.assertEqual((result['status'], result['deadline']), ('accept_feedback', 580))

    def test_service_and_repair_plan_share_correct_clock(self):
        result = self.call('grind-feedback-window', {'code': 'TOUCH-16'})
        self.assertEqual(result['status'], 'accept_feedback')
        self.assertEqual(result['deadline'], 580)
