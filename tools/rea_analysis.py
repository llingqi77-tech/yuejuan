"""Continue the REA investigation using its supported local CLI, retaining output."""
import json, pathlib, subprocess, sys

WORKSPACE=pathlib.Path(__file__).resolve().parents[1]
ANALYSIS=WORKSPACE/'analysis'
RUNTIME=pathlib.Path(r'C:\Users\admin\.local\share\rea-runtime\node_modules')
COMMAND=[str(RUNTIME/'node/bin/node.exe'),str(RUNTIME/'rea-agents/scripts/rea.mjs')]
SOURCE=r'D:\weixin\xwechat_files\wxid_he5vaqr4v1eh22_f5ff\msg\file\2026-11\秒阅AI阅卷V2.11.exe'

def run(args, destination):
    if destination.exists():
        return json.loads(destination.read_text(encoding='utf8'))
    completed=subprocess.run(COMMAND+args,cwd=str(pathlib.Path.home()),capture_output=True,encoding='utf8',timeout=180)
    if completed.returncode:
        raise RuntimeError(completed.stderr[:3000]+'\n'+completed.stdout[:3000])
    result=json.loads(completed.stdout)
    destination.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
    return result

bundle=json.loads((ANALYSIS/'rea-artifact.evidence.json').read_text(encoding='utf8'))
inventory=next(r['normalized_result'] for r in bundle['records'] if r['operation']=='inventory_artifact')
names={'main_window','config','llm_ocr.scoring','llm_ocr.client','llm_ocr.grading_records'}
selected=[o for o in inventory['occurrences'] if o.get('format_metadata',{}).get('source_name') in names]
args=['extract-artifact',SOURCE,'--output-root',str(ANALYSIS/'rea-extracted')]
for item in selected:
    args+=['--occurrence-id',item['occurrence_id']]
result=run(args+['--json'],ANALYSIS/'rea-extract-result.json')
print('Extraction evidence saved:',ANALYSIS/'rea-extract-result.json',flush=True)
paths=list((ANALYSIS/'rea-extracted').rglob('*.pyc'))
for path in paths:
    label=path.relative_to(ANALYSIS/'rea-extracted').as_posix().replace('/','_')
    if path.name not in ('main_window.pyc','scoring.pyc','config.pyc'):
        continue
    output=ANALYSIS/(label+'.evidence.json')
    result=run(['inspect-python-pyc',str(path),'--max-objects','65536','--json'],output)
    print('PYC:',path.name,'Evidence:',result.get('evidence_id'),'saved:',output.name,flush=True)
