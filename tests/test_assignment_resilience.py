import unittest
from unittest.mock import Mock, patch

from app.services.gemini_client import GeminiClient, GeminiClientError, GeminiKeyManager


class GeminiResilience(unittest.TestCase):
    def test_structured_output_and_attempt_budget_reach_provider(self):
        response = Mock(status_code=200, ok=True)
        response.json.return_value = {'candidates': [{'content': {'parts': [{'text': '{"ok": true}'}]}}]}
        client = GeminiClient(GeminiKeyManager(['test']), 'test-model')
        schema = {'type': 'OBJECT', 'properties': {'ok': {'type': 'BOOLEAN'}}}
        with patch('app.services.gemini_client.requests.post', return_value=response) as request:
            client.generate_text('question', response_schema=schema, per_attempt_seconds=15)
        generation = request.call_args.kwargs['json']['generationConfig']
        self.assertEqual(generation['responseMimeType'], 'application/json')
        self.assertEqual(generation['responseSchema'], schema)
        self.assertLessEqual(sum(request.call_args.kwargs['timeout']), 15)

    def test_fast_thinking_is_sent_only_to_gemini_3_flash(self):
        response = Mock(status_code=200, ok=True)
        response.json.return_value = {'candidates': [{'content': {'parts': [{'text': 'hint'}]}}]}
        for model, thinking_level, expected in [('gemini-3.5-flash', 'minimal', {'thinkingLevel': 'minimal'}),
                ('gemini-3.5-flash', 'high', {'thinkingLevel': 'high'}),
                ('gemini-3.5-flash', '', None), ('gemini-2.5-flash', 'minimal', None)]:
            with self.subTest(model=model, thinking_level=thinking_level):
                client = GeminiClient(GeminiKeyManager(['test']), model, thinking_level=thinking_level)
                with patch('app.services.gemini_client.requests.post', return_value=response) as request:
                    client.generate_text('question')
                generation = request.call_args.kwargs['json']['generationConfig']
                self.assertEqual(generation.get('thinkingConfig'), expected)

    def test_assignment_chat_distinguishes_provider_reply_from_fallback(self):
        import tempfile
        from types import SimpleNamespace
        from app import create_app
        from app.services.auth_service import create_student
        from app.services.assignment_service import list_tasks

        with tempfile.TemporaryDirectory() as directory:
            app = create_app()
            app.config.update(TESTING=True, DATA_DIR=directory, GEMINI_API_KEYS=['test'])
            with app.app_context():
                create_student('diagnostic', 'test-password', 'Test', 'School', '10A', 'teacher01')
                task = list_tasks(active_only=True)[0]
            client = app.test_client()
            with client.session_transaction() as session:
                session.update(role='student', student_username='diagnostic')
            client.post('/api/modules/assignments/consent', json={'task_id': task['id']})
            attempt = client.post('/api/modules/assignments/start', json={'task_id': task['id']}).json['attempt']
            provider = Mock()
            provider.generate_text.side_effect = [GeminiClientError('ReadTimeout'),
                SimpleNamespace(text='Em hãy kiểm chứng bằng chứng.', model='test-model', key_index=0, attempts=1)]
            with patch('app.routes.GeminiClient.from_app_config', return_value=provider):
                for available in (False, True):
                    response = client.post('/api/modules/assignments/chat', json={
                        'task_id': task['id'], 'attempt_id': attempt['id'], 'message': 'Hãy giải thích thêm'})
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.json['ai_available'], available)
                    self.assertTrue(response.json['answer'])

    def test_default_budget_stops_retrying_other_keys(self):
        client = GeminiClient(GeminiKeyManager(['test-a', 'test-b']), 'test-model')
        with patch('app.services.gemini_client.time.monotonic', side_effect=[0, 0, 36]), \
             patch.object(client, '_request_with_key', side_effect=GeminiClientError('timeout')) as request:
            with self.assertRaises(GeminiClientError):
                client.generate_text('question')
        self.assertEqual(request.call_count, 1)
        self.assertEqual(request.call_args.args[2], 35)

    def test_network_error_does_not_expose_key_in_exception_or_status(self):
        import requests
        client = GeminiClient(GeminiKeyManager(['private-test-secret']), 'test-model')
        with patch('app.services.gemini_client.requests.post', side_effect=requests.Timeout('url?key=private-test-secret')):
            with self.assertRaises(GeminiClientError) as error:
                client.generate_text('question')
        self.assertNotIn('private-test-secret', str(error.exception))
        self.assertNotIn('private-test-secret', client.key_manager.status()[0]['last_error'])

    def test_timeout_moves_to_next_key_and_cools_down_slow_key(self):
        import requests

        response = Mock(status_code=200, ok=True)
        response.json.return_value = {'candidates': [{'content': {'parts': [{'text': 'reply'}]}}]}
        client = GeminiClient(GeminiKeyManager(['slow-key', 'working-key']), 'test-model')
        with patch('app.services.gemini_client.requests.post', side_effect=[requests.ReadTimeout(), response]) as request:
            result = client.generate_text('question', max_attempts=2, deadline_seconds=35, per_attempt_seconds=17)
        self.assertEqual(result.text, 'reply')
        self.assertEqual(result.attempts, 2)
        self.assertEqual(result.key_index, 1)
        self.assertEqual(client.key_manager.status()[0]['status'], 'cooldown')
        self.assertEqual(request.call_count, 2)
        self.assertLessEqual(sum(request.call_args_list[0].kwargs['timeout']), 17)

    def test_key_with_repeated_errors_is_deprioritized_after_cooldown(self):
        manager = GeminiKeyManager(['unreliable', 'healthy-a', 'healthy-b'])
        manager._states[0].consecutive_errors = 2
        self.assertEqual([manager.next_key().index for _ in range(6)], [1, 2, 1, 2, 1, 2])

    def test_socratic_request_splits_timeout_budget_across_keys(self):
        import tempfile
        from app import create_app

        with tempfile.TemporaryDirectory() as directory:
            app = create_app()
            app.config.update(TESTING=True, DATA_DIR=directory, GEMINI_API_KEYS=['test'])
            client = app.test_client()
            client.get('/app')  # Creates the demo guest session.
            provider = Mock()
            provider.generate_text.side_effect = GeminiClientError('ReadTimeout')
            with patch('app.routes.GeminiClient.from_app_config', return_value=provider):
                response = client.post('/api/modules/socratic/message', json={
                    'messages': [{'role': 'user', 'content': 'Hi'}], 'stage_index': 0})
            self.assertEqual(response.status_code, 200)
            self.assertFalse(response.json['meta']['ai_available'])
            self.assertEqual(response.json['meta']['model'], 'fallback')
            self.assertEqual(response.json['stage_index'], 0)
            self.assertIn('gợi ý dự phòng', response.json['ai_message'])
            self.assertEqual(provider.generate_text.call_args.kwargs, {
                'max_attempts': 2, 'deadline_seconds': 60, 'per_attempt_seconds': 30})

    def test_retries_share_time_budget(self):
        client = GeminiClient(GeminiKeyManager(['test-a', 'test-b']), 'test-model')
        with patch('app.services.gemini_client.time.monotonic', side_effect=[0, 0, 18.1]), \
             patch.object(client, '_request_with_key', side_effect=GeminiClientError('timeout')) as request:
            with self.assertRaises(GeminiClientError):
                client.generate_text('question', deadline_seconds=18)
        self.assertEqual(request.call_count, 1)

    def test_invalid_json_becomes_handled_provider_error(self):
        client = GeminiClient(GeminiKeyManager(['test']), 'test-model')
        response = Mock(status_code=200, ok=True)
        response.json.side_effect = ValueError('not JSON')
        with patch('app.services.gemini_client.requests.post', return_value=response):
            with self.assertRaises(GeminiClientError):
                client.generate_text('question', deadline_seconds=18)

    def test_network_timeouts_fit_remaining_budget(self):
        client = GeminiClient(GeminiKeyManager(['test']), 'test-model')
        response = Mock(status_code=200, ok=True)
        response.json.return_value = {'candidates': [{'content': {'parts': [{'text': 'hint'}]}}]}
        with patch('app.services.gemini_client.requests.post', return_value=response) as request:
            result = client.generate_text('question', deadline_seconds=18)
        self.assertEqual(result.text, 'hint')
        self.assertLessEqual(sum(request.call_args.kwargs['timeout']), 18)
