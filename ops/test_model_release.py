import unittest
from unittest.mock import patch

from ops import model_release


class ModelReleaseTests(unittest.TestCase):
    def test_replacement_publishes_to_both_groups_and_keeps_scoped_keys_safe(self):
        groups = [
            {'id': gid, 'platform': 'composite', 'model_allowlist': {'enabled': True, 'models': ['old', 'other']},
             'model_pricing': [{'models': ['old', 'other'], 'input_price': 1e-6}]}
            for gid in (9, 103)
        ]
        before = {
            'groups': groups,
            'accounts': [{'id': 66, 'platform': 'openai', 'status': 'active', 'schedulable': True,
                          'model_mapping': {'old': 'nvidia/old', 'other': 'nvidia/other'}, 'extra': {}}],
            'composite_model_routes': [{'id': 10, 'group_id': 9, 'public_model': 'old',
                                        'upstream_model': 'old', 'target_platform': 'openai', 'enabled': True}],
            'channel_monitors': [{'id': 3, 'primary_model': 'old', 'name': 'Old', 'enabled': True}],
            'api_keys': [{'id': 4, 'allowed_models': ['old'], 'status': 'active'},
                         {'id': 5, 'allowed_models': ['old', 'other'], 'status': 'active'}],
        }
        spec = {'retire': ['old', 'nvidia/old'], 'publish': [
            {'id': 'new', 'account_id': 66, 'upstream_model': 'nvidia/new',
             'pricing': {'input_price': 1e-6, 'output_price': 2e-6}, 'monitor_from': 'old'}
        ]}
        with (
            patch.object(model_release, 'snapshot', return_value=before),
            patch.object(model_release, 'sql', return_value='1'),
        ):
            _, after, routes, memberships = model_release.configuration(spec, {})
        self.assertEqual([g['model_allowlist']['models'] for g in after['groups']], [['other', 'new']] * 2)
        self.assertEqual(after['groups'][0]['model_pricing'][0]['models'], ['other'])
        self.assertEqual(routes, [(9, 'new', 'openai'), (103, 'new', 'openai')])
        self.assertEqual(memberships, [])
        self.assertFalse(after['composite_model_routes'][0]['enabled'])
        self.assertEqual(after['channel_monitors'][0]['primary_model'], 'new')
        self.assertEqual(after['api_keys'][0]['status'], 'disabled')
        self.assertEqual(after['api_keys'][1]['allowed_models'], ['other'])
        self.assertEqual(before['groups'][0]['model_allowlist']['models'], ['old', 'other'])
