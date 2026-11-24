"""An actual loopback HTTP exchange validates the service/store integration offline."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import tempfile
import threading
import unittest

from replica.core import AppStore, DEFAULTS, GradingService


class LocalFlowTests(unittest.TestCase):
    def test_http_grading_to_record_correction_and_export(self):
        received=[]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def do_POST(self):
                payload=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                received.append((self.path,payload))
                result={'student_answer':'光合作用产生氧气','score':8.5,'analysis':'命中主要要点，表述仍有遗漏。'}
                body=json.dumps({'choices':[{'message':{'content':json.dumps(result,ensure_ascii=False)}}], 'usage':{'prompt_tokens':40,'completion_tokens':20,'total_tokens':60}}).encode()
                self.send_response(200);self.send_header('Content-Type','application/json')
                self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            with tempfile.TemporaryDirectory() as temp:
                cfg=dict(DEFAULTS,base_url=f'http://127.0.0.1:{server.server_port}/v1',api_key='dummy-local-test',model='test-only',question='说明植物光合作用的作用',reference_answer='制造有机物并释放氧气',rubric='按要点评分',max_score=10,score_step=.5)
                result=GradingService(cfg).grade(student_text='光合作用产生氧气')
                self.assertEqual(result['score'],8.5)
                self.assertEqual(received[0][0],'/v1/chat/completions')
                self.assertEqual(received[0][1]['model'],'test-only')
                store=AppStore(Path(temp))
                record=store.save_record(dict(result,max_score=10,score_step=.5))
                store.correct_record(record['id'],9,'人工复核补充半分')
                store.export_csv(Path(temp)/'results.csv')
                store.report_html(Path(temp)/'report.html')
                self.assertEqual(store.list_records()[0]['score'],9)
                self.assertEqual(store.stats()['average'],9)
                self.assertTrue((Path(temp)/'report.html').is_file())
        finally:
            server.shutdown();server.server_close();thread.join(timeout=2)


if __name__=='__main__': unittest.main()
