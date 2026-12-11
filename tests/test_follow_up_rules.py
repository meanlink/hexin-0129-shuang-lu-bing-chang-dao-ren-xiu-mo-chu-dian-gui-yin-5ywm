"""轮检阈值规则的持久状态、脏输入及在线操作。"""
from tests.setup_case import Scenario


class FollowUpRulesTests(Scenario):
    def test_seed_does_not_replace_live_revision(self):
        from app import seed
        self.call('withdraw-follow-up-rule', {'code': 'LIMIT-S', 'if_revision': 1})
        seed(self.path)
        record = self.call('get-follow-up-rule', {'code': 'LIMIT-S'})
        self.assertEqual((record['revision'], record['withdrawn']), (2, 1))

    def test_dirty_key_rejected(self):
        payload = {'code': 'LIMIT-S', 'batch': 'GS-9', 'allow_rate': 0.25, 'prior_ok': 4, 'prior_flag': 1, 'samples_min': 1, 'guard_minutes': 75, 'reviewer': '夜间场长'}
        payload['code'] = ' bad / internal '
        self.rejected('register-follow-up-rule', payload, 'invalid_field')
        self.assertEqual(len(self.call('browse-follow-up-rule')['items']), 1)

    def test_duplicate_code_keeps_original_history(self):
        self.rejected('register-follow-up-rule', {'code': 'LIMIT-S', 'batch': 'GS-9', 'allow_rate': 0.25, 'prior_ok': 4, 'prior_flag': 1, 'samples_min': 1, 'guard_minutes': 75, 'reviewer': '夜间场长'}, 'duplicate_code')
        history = self.call('revisions-follow-up-rule', {'code': 'LIMIT-S'})['revisions']
        self.assertEqual([r['action'] for r in history], ['registered'])
        self.assertEqual(history[0]['snapshot']['code'], 'LIMIT-S')

    def test_old_writer_cannot_replace_current_state(self):
        self.rejected('revise-follow-up-rule', {'code': 'LIMIT-S', 'if_revision': 2}, 'stale_revision')
        self.assertEqual(self.call('get-follow-up-rule', {'code': 'LIMIT-S'})['revision'], 1)

    def test_withdrawal_changes_online_list_but_preserves_history(self):
        self.call('withdraw-follow-up-rule', {'code': 'LIMIT-S', 'if_revision': 1})
        self.assertNotIn('LIMIT-S', [row['code'] for row in self.call('browse-follow-up-rule')['items']])
        changes = self.call('revisions-follow-up-rule', {'code': 'LIMIT-S'})['revisions']
        self.assertEqual([(r['revision'], r['snapshot']['withdrawn']) for r in changes], [(2, 1), (1, 0)])

    def test_unknown_filter_is_not_silently_ignored(self):
        self.rejected('browse-follow-up-rule', {'star_meter': 1}, 'unknown_fields')
        results = self.call('browse-follow-up-rule', {'batch': 'GS-9'}, 'viewer')['items']
        self.assertTrue(any(row['code'] == 'LIMIT-S' for row in results))

    def test_reviewer_permissions(self):
        self.rejected('withdraw-follow-up-rule', {'code': 'LIMIT-S', 'if_revision': 1}, 'forbidden', 'viewer')
        self.assertEqual(self.call('get-follow-up-rule', {'code': 'LIMIT-S'}, 'viewer')['withdrawn'], 0)

    def test_noop_does_not_advance_revision(self):
        record = self.call('revise-follow-up-rule', {'code': 'LIMIT-S', 'if_revision': 1})
        self.assertEqual(record['revision'], 1)
        self.assertEqual(len(self.call('revisions-follow-up-rule', {'code': 'LIMIT-S'})['revisions']), 1)

    def test_new_matching_complaint_moves_inspection(self):
        self.call('register-grind-feedback',{'code':'FB-NEW','touch':'TOUCH-16','skate':'SK-R6','reported':570,
                  'kind':'needs_review','participant':'H-78','trace_key':'b-255','consent':1})
        report = self.call('recommend-next-skate-check',{'code':'LIMIT-S','skate':'SK-R6','at':700})
        self.assertEqual(report['status'],'early_check')
        self.assertEqual(report['matched'],2)
        self.assertAlmostEqual(report['review_probability'],2/7)

    def test_withdrawn_touch_drops_verified_prior_reply(self):
        self.call('withdraw-grind-touch',{'code':'TOUCH-16','if_revision':1})
        result = self.call('recommend-next-skate-check',{'code':'LIMIT-S','skate':'SK-R6','at':700})
        self.assertEqual(result['status'],'scheduled_only')

    def test_valid_feedback_supports_regular_check(self):
        result = self.call('recommend-next-skate-check', {'code': 'LIMIT-S', 'skate': 'SK-R6', 'at': 700})
        self.assertEqual(result['status'], 'regular_check')
        self.assertEqual(result['matched'], 1)
