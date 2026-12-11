"""修磨回访证据的持久状态、脏输入及在线操作。"""
from tests.setup_case import Scenario


class SkaterFeedbackTests(Scenario):
    def test_seed_does_not_replace_live_revision(self):
        from app import seed
        self.call('withdraw-grind-feedback', {'code': 'FB-26', 'if_revision': 1})
        seed(self.path)
        record = self.call('get-grind-feedback', {'code': 'FB-26'})
        self.assertEqual((record['revision'], record['withdrawn']), (2, 1))

    def test_dirty_key_rejected(self):
        payload = {'code': 'FB-26', 'touch': 'TOUCH-16', 'skate': 'SK-R6', 'reported': 554, 'kind': 'satisfied', 'participant': 'H-77', 'trace_key': 'b-254', 'consent': 1}
        payload['code'] = ' bad / internal '
        self.rejected('register-grind-feedback', payload, 'invalid_field')
        self.assertEqual(len(self.call('browse-grind-feedback')['items']), 3)

    def test_duplicate_code_keeps_original_history(self):
        self.rejected('register-grind-feedback', {'code': 'FB-26', 'touch': 'TOUCH-16', 'skate': 'SK-R6', 'reported': 554, 'kind': 'satisfied', 'participant': 'H-77', 'trace_key': 'b-254', 'consent': 1}, 'duplicate_code')
        history = self.call('revisions-grind-feedback', {'code': 'FB-26'})['revisions']
        self.assertEqual([r['action'] for r in history], ['registered'])
        self.assertEqual(history[0]['snapshot']['code'], 'FB-26')

    def test_old_writer_cannot_replace_current_state(self):
        self.rejected('revise-grind-feedback', {'code': 'FB-26', 'if_revision': 2}, 'stale_revision')
        self.assertEqual(self.call('get-grind-feedback', {'code': 'FB-26'})['revision'], 1)

    def test_withdrawal_changes_online_list_but_preserves_history(self):
        self.call('withdraw-grind-feedback', {'code': 'FB-26', 'if_revision': 1})
        self.assertNotIn('FB-26', [row['code'] for row in self.call('browse-grind-feedback')['items']])
        changes = self.call('revisions-grind-feedback', {'code': 'FB-26'})['revisions']
        self.assertEqual([(r['revision'], r['snapshot']['withdrawn']) for r in changes], [(2, 1), (1, 0)])

    def test_unknown_filter_is_not_silently_ignored(self):
        self.rejected('browse-grind-feedback', {'star_meter': 1}, 'unknown_fields')
        results = self.call('browse-grind-feedback', {'touch': 'TOUCH-16'}, 'viewer')['items']
        self.assertTrue(any(row['code'] == 'FB-26' for row in results))

    def test_reviewer_permissions(self):
        self.rejected('withdraw-grind-feedback', {'code': 'FB-26', 'if_revision': 1}, 'forbidden', 'viewer')
        self.assertEqual(self.call('get-grind-feedback', {'code': 'FB-26'}, 'viewer')['withdrawn'], 0)

    def test_noop_does_not_advance_revision(self):
        record = self.call('revise-grind-feedback', {'code': 'FB-26', 'if_revision': 1})
        self.assertEqual(record['revision'], 1)
        self.assertEqual(len(self.call('revisions-grind-feedback', {'code': 'FB-26'})['revisions']), 1)

    def test_foreign_skates_and_future_feedback_are_separated(self):
        result = self.call('attribute-grind-batch', {'batch': 'GS-9', 'at': 560})
        self.assertEqual(result['answers'], 1)
        self.assertEqual(result['satisfied'], 1)
        self.assertEqual(result['ignored'], {'FB-WRONG': 'skate_mismatch'})

    def test_outside_window_excluded_even_if_later_reported(self):
        result = self.call('attribute-grind-batch', {'batch': 'GS-9', 'at': 700})
        self.assertEqual(result['answers'], 1)
        self.assertEqual(result['ignored'], {'FB-WRONG': 'skate_mismatch', 'FB-LATE': 'outside_feedback_window'})
