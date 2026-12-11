"""双刀冰鞋登记的持久状态、脏输入及在线操作。"""
from tests.setup_case import Scenario


class SkatePairsTests(Scenario):
    def test_seed_does_not_replace_live_revision(self):
        from app import seed
        self.call('withdraw-skate-pair', {'code': 'SK-R6', 'if_revision': 1})
        seed(self.path)
        record = self.call('get-skate-pair', {'code': 'SK-R6'})
        self.assertEqual((record['revision'], record['withdrawn']), (2, 1))

    def test_dirty_key_rejected(self):
        payload = {'code': 'SK-R6', 'inventory': 'ICE-020', 'blade': 'rental', 'home': '北台练习冰', 'equivalent_minutes': 120, 'pull_from_rack': 0, 'next_limit': 285}
        payload['code'] = ' bad / internal '
        self.rejected('register-skate-pair', payload, 'invalid_field')
        self.assertEqual(len(self.call('browse-skate-pair')['items']), 2)

    def test_duplicate_code_keeps_original_history(self):
        self.rejected('register-skate-pair', {'code': 'SK-R6', 'inventory': 'ICE-020', 'blade': 'rental', 'home': '北台练习冰', 'equivalent_minutes': 120, 'pull_from_rack': 0, 'next_limit': 285}, 'duplicate_code')
        history = self.call('revisions-skate-pair', {'code': 'SK-R6'})['revisions']
        self.assertEqual([r['action'] for r in history], ['registered'])
        self.assertEqual(history[0]['snapshot']['code'], 'SK-R6')

    def test_old_writer_cannot_replace_current_state(self):
        self.rejected('revise-skate-pair', {'code': 'SK-R6', 'if_revision': 2}, 'stale_revision')
        self.assertEqual(self.call('get-skate-pair', {'code': 'SK-R6'})['revision'], 1)

    def test_withdrawal_changes_online_list_but_preserves_history(self):
        self.call('withdraw-skate-pair', {'code': 'SK-R6', 'if_revision': 1})
        self.assertNotIn('SK-R6', [row['code'] for row in self.call('browse-skate-pair')['items']])
        changes = self.call('revisions-skate-pair', {'code': 'SK-R6'})['revisions']
        self.assertEqual([(r['revision'], r['snapshot']['withdrawn']) for r in changes], [(2, 1), (1, 0)])

    def test_unknown_filter_is_not_silently_ignored(self):
        self.rejected('browse-skate-pair', {'star_meter': 1}, 'unknown_fields')
        results = self.call('browse-skate-pair', {'inventory': 'ICE-020'}, 'viewer')['items']
        self.assertTrue(any(row['code'] == 'SK-R6' for row in results))

    def test_reviewer_permissions(self):
        self.rejected('withdraw-skate-pair', {'code': 'SK-R6', 'if_revision': 1}, 'forbidden', 'viewer')
        self.assertEqual(self.call('get-skate-pair', {'code': 'SK-R6'}, 'viewer')['withdrawn'], 0)

    def test_noop_does_not_advance_revision(self):
        record = self.call('revise-skate-pair', {'code': 'SK-R6', 'if_revision': 1})
        self.assertEqual(record['revision'], 1)
        self.assertEqual(len(self.call('revisions-skate-pair', {'code': 'SK-R6'})['revisions']), 1)

    def test_planned_skating_shortens_remaining_minutes(self):
        result = self.call('skate-inspection-budget', {'code': 'SK-R6', 'upcoming': 25})
        self.assertEqual(result['remaining'], 140)

    def test_at_limit_requires_recheck(self):
        result = self.call('skate-inspection-budget', {'code': 'SK-R6', 'upcoming': 165})
        self.assertEqual(result['status'], 'due')
