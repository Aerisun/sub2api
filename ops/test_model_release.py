from pathlib import Path
import unittest
from unittest.mock import patch

from ops import generate_guide, model_release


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
        self.assertEqual(routes, [(9, 'new', 'openai', 'any'), (103, 'new', 'openai', 'any')])
        self.assertEqual(memberships, [])
        self.assertFalse(after['composite_model_routes'][0]['enabled'])
        self.assertEqual(after['channel_monitors'][0]['primary_model'], 'new')
        self.assertEqual(after['api_keys'][0]['status'], 'disabled')
        self.assertEqual(after['api_keys'][1]['allowed_models'], ['other'])
        self.assertEqual(before['groups'][0]['model_allowlist']['models'], ['old', 'other'])

    def test_same_id_replacement_updates_routing_catalog_and_probes(self):
        model = 'public-vector'
        groups = [
            {'id': gid, 'platform': 'composite', 'model_allowlist': {'enabled': True, 'models': [model]},
             'model_pricing': [{'models': [model], 'input_price': 4e-8}]}
            for gid in (9, 103)
        ]
        previous = {'id': 66, 'platform': 'openai', 'status': 'active', 'schedulable': True,
                    'model_mapping': {model: 'nvidia/embedding'}, 'extra': {}}
        target = {**previous, 'id': 111, 'model_mapping': {}}
        before = {
            'groups': groups, 'accounts': [previous, target], 'channel_monitors': [], 'api_keys': [],
            'composite_model_routes': [{'id': 25, 'group_id': 9, 'public_model': model,
                                        'upstream_model': 'old-name', 'target_platform': 'openai',
                                        'endpoint': 'embeddings', 'enabled': True}],
        }
        spec = {'publish': [{'id': model, 'account_id': 111, 'upstream_model': 'qwen3.7-text-embedding',
                             'replace': True, 'endpoint': 'embeddings', 'catalog': {'dimensions': 2560},
                             'monitor': {'body_override': {'dimensions': 256}}}]}
        with (
            patch.object(model_release, 'snapshot', return_value=before),
            patch.object(model_release, 'sql', return_value='0'),
        ):
            original, after, routes, memberships = model_release.configuration(spec, {'model_monitor_sources': {'openai': 67}})
        self.assertEqual(after['composite_model_routes'][0]['upstream_model'], model)
        self.assertEqual(routes, [(103, model, 'openai', 'embeddings')])
        self.assertEqual(memberships, [(111, 9), (111, 103)])
        self.assertEqual(after['accounts'][0]['model_mapping'], {})
        self.assertEqual(after['accounts'][1]['model_mapping'], {model: 'qwen3.7-text-embedding'})
        self.assertEqual([g['model_pricing'] for g in after['groups']], [g['model_pricing'] for g in groups])
        for group in after['groups']:
            self.assertEqual(group['model_allowlist']['model_details'][model]['kind'], 'embedding')
        probe, = after['new_monitors']
        self.assertEqual(probe['body_override'], {'dimensions': 256})
        self.assertEqual(probe['interval_seconds'], 14400)
        self.assertEqual(probe['jitter_seconds'], 0)
        self.assertIn('FROM channel_monitors WHERE id=67', '\n'.join(model_release.migration(original, after, routes, memberships)))

    def test_rename_transfers_prices_scoped_keys_and_existing_probe(self):
        old, new = 'old-rank', 'qwen3.7-text-rerank'
        price = {'models': [old], 'input_price': 6e-8, 'output_price': 0, 'platform': 'composite'}
        monitor = {'id': 4, 'primary_model': old, 'extra_models': [], 'enabled': True,
                   'api_mode': 'rerank', 'interval_seconds': 3600, 'body_override': None, 'last_checked_at': None}
        before = {
            'groups': [{'id': 103, 'platform': 'composite', 'model_allowlist': {'enabled': True, 'models': [old]},
                        'model_pricing': [price]}],
            'accounts': [{'id': 111, 'platform': 'openai', 'status': 'active', 'schedulable': True,
                          'model_mapping': {old: new}, 'extra': {}}],
            'channel_monitors': [monitor], 'composite_model_routes': [],
            'api_keys': [{'id': 123, 'group_id': 103, 'allowed_models': ['OLD-RANK'], 'status': 'active'}],
        }
        spec = {'publish': [{'id': new, 'rename_from': old, 'account_id': 111, 'upstream_model': new,
                             'endpoint': 'rerank'}]}
        with (
            patch.object(model_release, 'snapshot', return_value=before),
            patch.object(model_release, 'sql', return_value='1'),
        ):
            _, after, routes, _ = model_release.configuration(spec, {'model_monitor_sources': {'openai': 67}})
        self.assertEqual(after['groups'][0]['model_pricing'], [{**price, 'models': [new]}])
        self.assertEqual(after['groups'][0]['model_allowlist']['models'], [new])
        self.assertEqual(after['accounts'][0]['model_mapping'], {new: new})
        self.assertEqual(after['channel_monitors'], [{**monitor, 'primary_model': new}])
        self.assertEqual(after['new_monitors'], [])
        self.assertEqual(after['api_keys'][0]['allowed_models'], [new])
        self.assertEqual(after['api_keys'][0]['status'], 'active')
        self.assertEqual(routes, [(103, new, 'openai', 'rerank')])

    def test_guide_examples_use_current_retrieval_ids(self):
        content = Path(generate_guide.GUIDE).read_text()
        models = ['test-embedding', 'test-rerank']
        details = {models[0]: {'kind': 'embedding'}, models[1]: {'kind': 'rerank'}}
        examples = generate_guide.render_retrieval_examples(content, models, details)
        self.assertEqual(examples.count('"model": "test-embedding"'), 2)
        self.assertEqual(examples.count('"model": "test-rerank"'), 2)
        self.assertIn("model = 'test-embedding'", examples)
        self.assertIn("model = 'test-rerank'", examples)

    def test_scoped_accounts_share_public_id_and_recase_existing_routes(self):
        old = 'Existing-Model'
        model = 'new-model'
        price = {'input_price': 1e-6, 'output_price': 2e-6}
        group_ids = (9, 103)
        account_ids = (11, 12)
        before = {
            'groups': [
                {'id': gid, 'platform': 'composite', 'model_allowlist': {'enabled': True, 'models': [old]},
                 'model_pricing': [{**price, 'models': [old]}], 'model_routing_enabled': True,
                 'model_routing': {old: [ident]}} for gid, ident in zip(group_ids, account_ids)
            ],
            'accounts': [{'id': ident, 'platform': 'openai', 'status': 'active', 'schedulable': True,
                          'model_mapping': {old: 'provider/Existing'}, 'extra': {}} for ident in account_ids],
            'composite_model_routes': [{'id': 10, 'group_id': 9, 'public_model': old, 'upstream_model': old,
                                        'target_platform': 'openai', 'endpoint': 'any', 'enabled': True}],
            'channel_monitors': [],
            'api_keys': [{'id': 8, 'group_id': 103, 'status': 'active', 'allowed_models': [old]}],
        }
        spec = {'canonical_ids': [old.lower()], 'publish': [
            {'id': model, 'group_ids': [gid], 'account_id': account,
             'upstream_model': f'provider-{account}/New', 'pricing': price, 'monitor': False}
            for gid, account in zip(group_ids, account_ids)
        ]}
        with (
            patch.object(model_release, 'snapshot', return_value=before),
            patch.object(model_release, 'sql', return_value='1'),
        ):
            _, after, routes, _ = model_release.configuration(spec, {})
        self.assertEqual(routes, [(gid, model, 'openai', 'any') for gid in group_ids])
        for group, account, ident in zip(after['groups'], after['accounts'], account_ids):
            self.assertEqual(group['model_allowlist']['models'], [old.lower(), model])
            self.assertEqual(group['model_routing'], {old.lower(): [ident], model: [ident]})
            self.assertEqual(account['model_mapping'], {old.lower(): 'provider/Existing', model: f'provider-{ident}/New'})
        self.assertEqual(after['api_keys'][0]['allowed_models'], [old.lower()])
        self.assertTrue(after['composite_model_routes'][0]['enabled'])
        self.assertEqual(after['composite_model_routes'][0]['public_model'], old.lower())
        self.assertEqual(after['new_monitors'], [])
