"""Offline contract tests. HTTP responses use dummy keys and never leave this process."""

import csv
import json
import math
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from PIL import Image
import requests

from replica.core import (
    AppStore, DEFAULTS, GradingCancelled, GradingError, GradingService,
    StoreError, validate_score,
)


class ScoreTests(unittest.TestCase):
    def test_valid_boundaries_and_decimal_steps(self):
        for value, maximum, step in [(0, 10, .5), ('7.5', 10, .5),
                                     (10, 10, .5), (.3, 1, .1)]:
            with self.subTest(value=value):
                self.assertEqual(validate_score(value, maximum, step), float(value))

    def test_rejects_invalid_scores_without_rounding_or_clamping(self):
        for value in [True, None, [], {}, '', '8/10', '7分', '1+2',
                      -0.5, 10.5, 7.25, math.nan, math.inf, 'NaN', 'Infinity']:
            with self.subTest(value=repr(value)):
                with self.assertRaises(ValueError):
                    validate_score(value, 10, .5)

    def test_invalid_score_settings(self):
        for maximum, step in [(0, .5), (10, 0), (10, -1), (10, 11),
                              (math.inf, .5), (True, .5), (10, math.nan)]:
            with self.subTest(maximum=maximum, step=step):
                with self.assertRaises(ValueError):
                    validate_score(1, maximum, step)


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.store = AppStore(self.root)

    def tearDown(self):
        self.temp.cleanup()

    def save(self, **changes):
        return self.store.save_record(dict(score=7.5, max_score=10,
            score_step=.5, student_answer='学生答案', analysis='按要点给分', **changes))

    def test_defaults_and_durable_record_correction(self):
        self.assertEqual(self.store.load_config(), DEFAULTS)
        record = self.save()
        self.store.save_example(record['id'])
        corrected = self.store.correct_record(record['id'], 8, '补认一个要点')
        corrected = self.store.correct_record(record['id'], 8.5, '复核')
        self.assertEqual(corrected['ai_score'], 7.5)
        self.assertTrue(corrected['score_corrected'])
        self.assertTrue(corrected['is_example'])
        self.assertEqual(len(corrected['corrections']), 2)
        stored = AppStore(self.root).list_records()[0]
        self.assertEqual(stored['score'], 8.5)
        self.assertEqual(stored['correction_note'], '复核')
        self.assertTrue(stored['timestamp'])
        self.assertEqual(self.store.stats()['average'], 8.5)
        with self.assertRaises(ValueError):
            self.store.correct_record(record['id'], 9.1, '')
        self.assertEqual(self.store.list_records()[0]['score'], 8.5)

    def test_csv_guards_all_text_cells_and_report_escapes_html(self):
        self.store.save_record(dict(score=5, student_answer=' \t=HYPERLINK("evil")',
            question='<script>alert(1)</script>', analysis='+SUM(1,2)',
            model='@formula', correction_note='-danger'))
        output = self.root / 'output.csv'
        self.store.export_csv(output)
        with output.open(encoding='utf-8-sig', newline='') as handle:
            row = next(csv.DictReader(handle))
        self.assertTrue(row['student_answer'].startswith("'"))
        self.assertTrue(row['analysis'].startswith("'"))
        self.assertTrue(row['model'].startswith("'"))
        self.assertTrue(row['correction_note'].startswith("'"))
        self.assertEqual(float(row['score']), 5)
        report = self.root / 'report.html'
        self.store.report_html(report)
        html = report.read_text(encoding='utf-8')
        self.assertNotIn('<script>alert', html)
        self.assertIn('&lt;script&gt;', html)

    def test_corruption_is_explicit_and_original_file_preserved(self):
        self.save()
        record_path = self.root / 'records.json'
        record_path.write_text('{broken', encoding='utf-8')
        for operation in [self.store.list_records, self.store.stats, self.save]:
            with self.subTest(operation=operation.__name__):
                with self.assertRaisesRegex(StoreError, '损坏'):
                    operation()
                self.assertEqual(record_path.read_text(encoding='utf-8'), '{broken')
        config_path = self.root / 'config.json'
        config_path.write_text('[]', encoding='utf-8')
        with self.assertRaises(StoreError):
            self.store.save_config(DEFAULTS)
        self.assertEqual(config_path.read_text(encoding='utf-8'), '[]')

    def test_atomic_failure_keeps_previous_data(self):
        self.save()
        before = (self.root / 'records.json').read_bytes()
        with patch('replica.core.os.replace', side_effect=OSError('disk failure')):
            with self.assertRaises(StoreError):
                self.save()
        self.assertEqual((self.root / 'records.json').read_bytes(), before)
        self.assertEqual(len(self.store.list_records()), 1)
        self.assertFalse(list(self.root.glob('*.tmp')))

    def test_secrets_are_not_persisted_in_records(self):
        self.save(api_key='dummy-secret', config={'api_key': 'dummy-nested'},
                  usage={'authorization': 'Bearer dummy'})
        raw = (self.root / 'records.json').read_text(encoding='utf-8')
        for secret in ['dummy-secret', 'dummy-nested', 'Bearer dummy']:
            self.assertNotIn(secret, raw)

    @unittest.skipUnless(os.name == 'nt', 'Windows DPAPI integration')
    def test_windows_dpapi_roundtrip_and_no_plaintext(self):
        config = dict(DEFAULTS, api_key='sk-dummy-secret-not-a-real-key')
        self.store.save_config(config)
        raw = (self.root / 'config.json').read_text(encoding='utf-8')
        self.assertNotIn(config['api_key'], raw)
        self.assertNotIn('"api_key":', raw)
        self.assertEqual(AppStore(self.root).load_config()['api_key'], config['api_key'])
        self.store.save_config(dict(config, api_key=''))
        self.assertEqual(self.store.load_config()['api_key'], '')

    def test_unknown_record_does_not_create_fake_correction(self):
        with self.assertRaisesRegex(StoreError, '不存在'):
            self.store.correct_record('missing', 5, 'note')
        self.assertEqual(self.store.list_records(), [])

    def test_multiple_store_instances_serialize_thread_updates(self):
        errors = []
        def worker():
            try:
                AppStore(self.root).save_record(dict(score=5, student_answer='a', analysis='b'))
            except Exception as error:
                errors.append(error)
        threads = [threading.Thread(target=worker) for _ in range(12)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        self.assertEqual(len(self.store.list_records()), 12)


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.config = dict(DEFAULTS, api_key='sk-dummy-test-only',
            base_url='https://mock.invalid/v1', model='vision-test',
            question='解释原因', reference_answer='参考答案', rubric='两个要点各5分')
        self.sent = []
        self.responses = []
        self.send_patch = patch('requests.Session.send', side_effect=self.send)
        self.send_patch.start()
        self.addCleanup(self.send_patch.stop)

    def send(self, request, **kwargs):
        self.sent.append((request, kwargs))
        response = requests.Response()
        response.status_code = 200
        response._content = json.dumps(self.responses.pop(0), ensure_ascii=False).encode()
        response._content_consumed = True
        response.encoding = 'utf-8'
        response.request = request
        return response

    def reply(self, content, **changes):
        self.responses.append(dict(choices=[dict(finish_reason='stop',
            message={'content': content})], model='vision-test',
            usage={'prompt_tokens': 20, 'completion_tokens': 8, 'total_tokens': 28},
            **changes))

    def good_reply(self):
        self.reply(json.dumps(dict(score=7.5, student_answer='学生答案', analysis='缺少一个要点')))

    def test_text_grade_uses_real_chat_completion_request(self):
        self.good_reply()
        result = GradingService(self.config).grade(student_text='学生答案')
        request, options = self.sent[0]
        self.assertEqual(request.url, 'https://mock.invalid/v1/chat/completions')
        self.assertEqual(request.method, 'POST')
        self.assertEqual(request.headers['Authorization'], 'Bearer sk-dummy-test-only')
        body = json.loads(request.body)
        self.assertEqual(body['model'], 'vision-test')
        self.assertFalse(body['stream'])
        self.assertIn('学生答案', json.dumps(body, ensure_ascii=False))
        self.assertEqual(result['score'], 7.5)
        self.assertEqual(result['source'], 'text')
        self.assertEqual(result['usage']['total_tokens'], 28)
        self.assertGreaterEqual(result['elapsed_ms'], 0)
        self.assertFalse(options['allow_redirects'])
        self.assertNotIn('sk-dummy', json.dumps(result))

    def test_already_complete_endpoint_and_markdown_json(self):
        self.config['base_url'] += '/chat/completions/'
        self.reply('```json\n{"score": 5, "student_answer": "a", "analysis": "b"}\n```')
        self.assertEqual(GradingService(self.config).grade(student_text='a')['score'], 5)
        self.assertEqual(self.sent[0][0].url.count('/chat/completions'), 1)

    def test_malformed_output_never_becomes_success(self):
        invalid = ['garbage', '{}', '[5]', '{"score": 5}',
            '{"score":NaN,"student_answer":"a","analysis":"b"}',
            '{"score":5,"score":7,"student_answer":"a","analysis":"b"}',
            '{"score":10.5,"student_answer":"a","analysis":"b"}',
            '{"score":7.2,"student_answer":"a","analysis":"b"}',
            '{"score":"7/10","student_answer":"a","analysis":"b"}',
            '{"score":true,"student_answer":"a","analysis":"b"}',
            '{"score":5,"student_answer":"a","analysis":""}']
        for content in invalid:
            with self.subTest(content=content):
                self.reply(content)
                with self.assertRaises(GradingError):
                    GradingService(self.config).grade(student_text='a')

    def test_cancellation_before_and_after_request(self):
        event = threading.Event()
        event.set()
        with self.assertRaises(GradingCancelled):
            GradingService(self.config).grade(student_text='a', stop_event=event)
        self.assertEqual(self.sent, [])
        event.clear()
        self.good_reply()
        original = self.send
        def cancelled_send(*args, **kwargs):
            reply = original(*args, **kwargs)
            event.set()
            return reply
        with patch('requests.Session.send', side_effect=cancelled_send):
            with self.assertRaises(GradingCancelled):
                GradingService(self.config).grade(student_text='a', stop_event=event)

    def test_enhanced_recognition_is_separate_blind_call_with_usage_sum(self):
        self.config['enhanced_recog'] = True
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / 'answer.png'
            Image.new('RGB', (60, 30), 'white').save(image)
            self.reply('{"student_answer":"学生答案"}')
            self.good_reply()
            result = GradingService(self.config).grade(str(image))
        self.assertEqual(len(self.sent), 2)
        first = json.loads(self.sent[0][0].body)
        self.assertNotIn('参考答案', json.dumps(first, ensure_ascii=False))
        content = first['messages'][-1]['content']
        self.assertTrue(any(part.get('type') == 'image_url' and
            part['image_url']['url'].startswith('data:image/jpeg;base64,') for part in content))
        self.assertEqual(result['usage']['total_tokens'], 56)
        self.assertEqual(result['source'], 'image')

    def test_invalid_image_fails_before_http(self):
        with self.assertRaisesRegex(GradingError, '图片'):
            GradingService(self.config).grade('missing-answer.png')
        self.assertEqual(self.sent, [])

    def test_test_connection_and_criteria_use_http(self):
        self.reply('连接正常')
        self.assertIn('成功', GradingService(self.config).test_connection())
        self.reply('要点一5分，要点二5分。')
        self.assertIn('5分', GradingService(self.config).generate_criteria())
        self.assertEqual(len(self.sent), 2)

    def test_transport_errors_do_not_expose_credentials(self):
        secret = self.config['api_key']
        with patch('requests.Session.send', side_effect=requests.ConnectionError(secret)):
            with self.assertRaises(GradingError) as caught:
                GradingService(self.config).grade(student_text='a')
        self.assertNotIn(secret, str(caught.exception))
        self.assertIn('连接', str(caught.exception))

    def test_http_errors_are_chinese_and_do_not_echo_response(self):
        for code, hint in [(401, '密钥'), (429, '额度'), (500, '服务'), (302, '重定向')]:
            response = requests.Response()
            response.status_code = code
            response._content = self.config['api_key'].encode()
            response._content_consumed = True
            with self.subTest(code=code), patch('requests.Session.send', return_value=response):
                with self.assertRaisesRegex(GradingError, hint) as caught:
                    GradingService(self.config).grade(student_text='a')
                self.assertNotIn(self.config['api_key'], str(caught.exception))

    def test_truncated_or_invalid_api_envelope_fails(self):
        for reply in [{}, {'choices': []}, {'choices': [{'finish_reason': 'length',
            'message': {'content': '{"score": 5}'}}]}]:
            self.responses.append(reply)
            with self.assertRaises(GradingError):
                GradingService(self.config).grade(student_text='a')


if __name__ == '__main__':
    unittest.main()
