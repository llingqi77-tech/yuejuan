"""Buyer entry; optional bounded startup diagnostics for build acceptance."""
import json
from pathlib import Path
import sys
import traceback

if __name__ == '__main__':
    report = None
    if '--smoke-report' in sys.argv:
        index = sys.argv.index('--smoke-report')
        report = Path(sys.argv[index+1])
        del sys.argv[index:index+2]
    try:
        from replica.app import main
        main()
        if report is not None:
            report.write_text(json.dumps({'ok':True}),encoding='utf8')
    except Exception:
        if report is not None:
            report.write_text(json.dumps({'ok':False,'traceback':traceback.format_exc()}),encoding='utf8')
        raise
