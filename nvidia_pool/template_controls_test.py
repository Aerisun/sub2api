import json
from types import SimpleNamespace
import unittest
from nvidia_pool.server import (
    NEMOTRON_SUPER, NEMOTRON_SUPER_UPSTREAM, NvidiaServer, normalize_empty_tool_arguments, prepare_request,
)


class RetiredModelTests(unittest.TestCase):
    def test_retired_glm_models_cannot_reenter_the_pool(self):
        for model in ('z-ai/glm-5.2', 'z-ai/glm-5.3', 'z-ai/glm-5.3-flash'):
            with self.subTest(model=model), self.assertRaises(ValueError):
                prepare_request({'model':model,'reasoning_effort':'low'})


class StepTemplateTests(unittest.TestCase):
    def test_disabled_thinking_uses_supported_minimum_without_corrupting_content(self):
        for controls in [{'reasoning_effort':'none'},{'enable_thinking':False},{'thinking':{'type':'disabled'}}]:
            value=prepare_request({'model':'stepfun-ai/step-5-preview',**controls,'chat_template_kwargs':{'enable_thinking':False}})
            self.assertIs(value['chat_template_kwargs']['enable_thinking'],True)
            self.assertIs(value['chat_template_kwargs']['preserve_thinking'],True)
            self.assertEqual(value['reasoning_effort'],'low')

    def test_explicit_step_intensity_and_thinking_history_are_preserved(self):
        value=prepare_request({'model':'stepfun-ai/step-5-preview','reasoning_effort':'max','messages':[{'role':'assistant','reasoning_content':'prior thinking'}]})
        self.assertEqual(value['reasoning_effort'],'max')
        self.assertEqual(value['messages'][0]['reasoning_content'],'prior thinking')


class SuperVLTemplateTests(unittest.TestCase):
    def test_super_separates_public_text_from_the_private_vision_route(self):
        primary = NEMOTRON_SUPER_UPSTREAM
        server = object.__new__(NvidiaServer)
        with self.assertRaises(ValueError):
            server.prepare_request({'model': primary})
        request = server.prepare_request({'model': NEMOTRON_SUPER})
        self.assertEqual(request['model'], primary)
        self.assertEqual(request['reasoning_effort'], 'none')
        self.assertTrue(request['stream'])
        self.assertTrue(request['stream_options']['include_usage'])
        self.assertEqual(server.prepare_request({'model': NEMOTRON_SUPER, 'reasoning_effort': 'max'})['reasoning_effort'], 'high')
        with self.assertRaises(ValueError):
            server.prepare_request({'model': 'nvidia/nemotron-3-nano-omni-30b-a3b-reasoning'})

    def test_empty_function_arguments_are_normalized_only_for_an_empty_schema(self):
        wrapped = '{"parameters":"{}"}'
        functions = [{'name': name, 'arguments': wrapped} for name in ('empty', 'with_parameters')]
        value = {'choices': [{'message': {'tool_calls': [{'function': f} for f in functions]}}]}
        definitions = [{'name': 'empty', 'parameters': {'type': 'object', 'properties': {},
                        'additionalProperties': False}},
                       {'name': 'with_parameters', 'parameters': {'type': 'object',
                        'properties': {'parameters': {'type': 'string'}}}}]
        native = {'tools': [{'type': 'function', 'function': item} for item in definitions]}
        response = SimpleNamespace(request=SimpleNamespace(content=json.dumps(native).encode()))
        normalize_empty_tool_arguments(value, response)
        self.assertEqual([f['arguments'] for f in functions], ['{}', wrapped])

    def test_single_choice_json_uses_native_stream_without_losing_explicit_formats(self):
        server = object.__new__(NvidiaServer)
        for model in ('poolside/laguna-xs-2.1', 'nvidia/nemotron-3.5-lightning-30b-a3b'):
            with self.subTest(model=model):
                self.assertEqual(server.prepare_request({'model': model})['stream_options'], {'include_usage': True})
                for controls in ({'n': 2}, {'logprobs': True}, {'function_call': 'auto'}):
                    native = server.prepare_request({'model': model, 'stream': False, **controls})
                    self.assertFalse(native['stream'])
