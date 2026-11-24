"""Record final, bounded findings in Craft Anything and produce the audit report."""
import json
from craft_audit import call,AUDIT,ORIGINAL,ROOT

def evidence(label):
    return json.loads((AUDIT/(label+'.json')).read_text(encoding='utf8'))['id']

restored=ROOT/'restored/秒阅AI阅卷V2.11-原版运行包/秒阅AI阅卷V2.11.exe'
call('scope-runtime-restoration','core-brief-write',{
    'question':'审核上一版是否1:1，并按用户选择交付保留原版字节码与资源的原版运行包还原。',
    'purpose':'用户明确选择运行包还原，不要求可编辑源码；准许本机启动/关闭、窗口树与截图审核。',
    'targets':[ORIGINAL,str(restored)],
    'constraints':['不将原版运行包还原冒充独立源码重写','完整保留原始程序字节与授权逻辑','不填写密钥、不付费、不提交学生成绩','仅宣称实际完成的动态对照范围'],
    'done_when':'还原exe与源exe字节一致，内嵌成员资源一致，启动界面像素与控件树一致，外部依赖边界说明清楚。'})
call('old-replica-hypothesis-refuted','core-hypothesis-update',{
    'hypothesis_id':'hyp_1','status':'refuted','add_contradicting_evidence_ids':[evidence('original-packed'),evidence('replica-packed')],
    'note':'原版Python3.14而上一版独立实现Python3.15，已否定旧首版完全1:1。用户选择改为原版运行包还原。'})
findings=[
    ('finding-old-replica-fails','上一版阅卷工作台独立实现不能通过完全1:1审核：原版容器声明Python3.14，旧首版容器声明Python3.15，技术架构已存在可观测差异。',['original-packed','replica-packed'],'observed'),
    ('finding-runtime-byte-identity','最终交付按用户选择保留原始程序字节；原版与还原exe的SHA-256均为2fdab1ffbd0d38e6bc81b9ad4b4cbaf7c85f11ae48ee416019dc7c6c28b2eb7f，原字节码、资源、UI实现与依赖随相同发布文件原样保留。',['original-packed','restored-packed'],'derived'),
    ('finding-payload-identical','Craft分别从原版与还原exe提取5158个成员、184391003字节，均0跳过；两份提取目录的工件比较为identical，0增加、0删除、0更改、0移动。比较工具的coverage字段为unknown，不将其解释为完整运行语义覆盖。',['original-full-unpack','restored-full-unpack','payload-artifact-comparison'],'observed'),
    ('finding-initial-ui-pixel-identical','本机两次独立启动的AI设置页窗口截图均为1165×819；像素容差0时，954135个像素中差异为0，max_channel_delta为0，工具报告identical。此结论覆盖本次初始窗口快照，不冒充所有交互路径均已实测。',['original-window-capture','restored-window-capture','window-pixels-exact'],'observed'),
]
for label,statement,sources,confidence in findings:
    call(label,'core-finding-record',{'statement':statement,'evidence_ids':[evidence(s) for s in sources],'confidence':confidence})
call('external-behavior-unknown','core-unknown-add',{
    'domain':'external-state','question':'未填写API密钥、未付费、未提交学生成绩，因此模型线上结果、账号授权和真实平台收分没有逐项实测；保留相同程序不能固定外部服务状态。',
    'probes':['用户自行配置原有可用授权和API，在演练数据上比较','用指定的非正式阅卷平台验证一次填分和回执']})
call('final-plan','core-plan-update',{'steps':[
    {'title':'安装并验证Craft Anything','status':'done','why':'官方v0.6.1，校验和、CLI、Codex注册及MCP自检通过'},
    {'title':'审核旧独立首版','status':'done','why':'发现架构及功能差异，不通过完全1:1'},
    {'title':'按用户选择还原原版运行包','status':'done','why':'同字节exe、完整内嵌成员与资源、相同工件内容'},
    {'title':'窗口对照和验收记录','status':'done','why':'初始截图零像素差异；窗口树也相同。线上模型及实际收分未在授权范围内执行，已登记未知项'}]})
call('handoff-final','core-handoff-write',{'text':
    '用户已明确选择运行包还原（保留字节码资源、不要求可编辑源码），并允许本机窗口对照。'
    '最终文件位于 restored/秒阅AI阅卷V2.11-原版运行包/秒阅AI阅卷V2.11.exe，是原exe未修改的字节级副本，不是上一版Python3.15独立实现。'
    '已验证SHA及逐字节一致；Craft两份5158成员完整解包0跳过，工件比较无差异；AI设置初始截图1165x819，0差异像素；两份243节点窗口树JSON完全相同（本地额外比对）。'
    '所有截图捕获进程由Craft正常关闭。上一版源码与exe保留作历史，不作为最终1:1交付。'
    '未使用密钥、未付费、未批改真实学生卷、未绕过激活；外部状态未知，不能宣称所有线上路径实测通过。'
    '工具CLI位置已记录在tools/craft_audit.py，CodexMCP注册需重载；当前使用CLI。'} )
call('canonical-report-output','core-report-write',{'path':str(AUDIT/'Craft-运行包还原审核.html'),'format':'html','include_evidence':False})
print('FINAL REPORT',AUDIT/'Craft-运行包还原审核.html')
