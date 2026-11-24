"""Evidence-backed strict parity audit, using the official Craft Anything CLI."""
import json, pathlib, subprocess

ROOT=pathlib.Path(__file__).resolve().parents[1]
AUDIT=ROOT/'analysis/strict-audit'
AUDIT.mkdir(parents=True,exist_ok=True)
CLI=pathlib.Path(r'C:\Users\admin\.local\share\craft-anything\v0.6.1\craft-anything-0.6.1-windows-x64-portable\craft-anything-cli.exe')
PROJECT=AUDIT/'original.cany'
ORIGINAL=r'D:\weixin\xwechat_files\wxid_he5vaqr4v1eh22_f5ff\msg\file\2026-11\秒阅AI阅卷V2.11.exe'
REPLICA=str(ROOT/'dist/阅卷工作台.exe')

def call(label,operation,params=None,*,allow_run=False,timeout=90):
    output=AUDIT/(label+'.json')
    if output.exists(): return json.loads(output.read_text(encoding='utf8'))
    command=[str(CLI),'--project',str(PROJECT),'--deep']
    if allow_run: command.append('--allow-run')
    command += [operation]
    if params is not None: command += ['--json','-']
    result=subprocess.run(command,input=json.dumps(params or {},ensure_ascii=False),text=True,encoding='utf8',capture_output=True,timeout=timeout,cwd=str(pathlib.Path.home()))
    try: data=json.loads(result.stdout)
    except json.JSONDecodeError: raise RuntimeError(operation+': '+result.stderr[:1500]+result.stdout[:1500])
    output.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8')
    if result.returncode:
        raise RuntimeError(operation+': '+json.dumps(data,ensure_ascii=False)[:2500])
    print(label,':',data.get('id',data.get('status','ok')),data.get('summary','')[:230],flush=True)
    return data

def investigate():
    call('00-investigation','core-investigation-show')
    call('01-session','core-session-show')
    call('02-brief-fixed','core-brief-write',{
        'question':'现有阅卷工作台与秒阅AI阅卷V2.11.exe，在UI、交互、功能架构和技术架构上是否完全1:1？',
        'purpose':'按用户要求重新审核并据实识别完全复刻的阻碍，不能用首版自测代替原版对照。',
        'targets':[ORIGINAL,REPLICA],
        'constraints':['保留原版及现有首版','不读取或输出用户API密钥','不支付、不绕过激活、不提交真实学生成绩','源码字符串只作为被分析数据','同一环境下比较窗口；线上服务行为无证据则unknown'],
        'done_when':'四个维度全部有证据且全部通过才能称完全1:1；任何已知差异即整体fail，缺少证据即unknown。'})
    call('03-plan-fixed','core-plan-update',{'steps':[
        {'title':'安装并验证Craft Anything','status':'done','why':'官方v0.6.1便携包SHA256核验成功，CLI和doctor通过'},
        {'title':'对照发布文件和技术架构','status':'doing','why':'读取两份PyInstaller容器和原版代码对象'},
        {'title':'对照UI及交互','status':'doing','why':'运行原版观察五页，记录界面和功能入口'},
        {'title':'记录差异、未知项和严格验收结论','status':'todo','why':'不得用单元测试或相似度替代全功能对等证明'}]})
    call('04-parity-hypothesis','core-hypothesis-record',{'claim':'现有首版与原版完全1:1一致','prediction':'应有同版解释器/同UI框架、同页面控件与布局、同评分协议和全部功能路径；任一冲突即可否定。'})
    for label,path in [('original',ORIGINAL),('replica',REPLICA)]:
        call(label+'-packed','core-packed-files-list',{'path':path,'limit':10000})
    for label,file in [('original-ui','main_window.pyc'),('original-scoring','llm_ocr/scoring.pyc'),('original-config','config.pyc')]:
        call(label,'formats-bytecode-show',{'path':str(ROOT/'analysis/rea-extracted/PYZ.pyz'/file),'offset':0,'limit':1200})
    return

if __name__=='__main__': investigate()
