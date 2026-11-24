"""Verify the installed REA MCP server handshake, without analyzing or running targets."""
import json, pathlib, queue, subprocess, threading, time

base=pathlib.Path(r'C:\Users\admin\.local\share\rea-runtime\node_modules')
process=subprocess.Popen([str(base/'node/bin/node.exe'),str(base/'rea-agents/scripts/rea.mjs'),'mcp'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf8',cwd=str(pathlib.Path.home()))
messages=queue.Queue()
def read():
    for line in process.stdout:
        try: messages.put(json.loads(line))
        except json.JSONDecodeError: pass
threading.Thread(target=read,daemon=True).start()
errors=[]
def read_errors():
    for line in process.stderr: errors.append(line)
threading.Thread(target=read_errors,daemon=True).start()
def send(message):
    process.stdin.write(json.dumps(message)+'\n');process.stdin.flush()
def receive(identifier):
    deadline=time.monotonic()+25
    while time.monotonic()<deadline:
        try: message=messages.get(timeout=1)
        except queue.Empty: continue
        if message.get('id')==identifier:
            if 'error' in message: raise RuntimeError(message['error'])
            return message['result']
    raise TimeoutError('REA MCP handshake timed out: '+''.join(errors[-5:]))
try:
    send(dict(jsonrpc='2.0',id=1,method='initialize',params=dict(protocolVersion='2024-11-05',capabilities={},clientInfo=dict(name='replica-install-verification',version='1.0'))))
    initialized=receive(1)
    send(dict(jsonrpc='2.0',method='notifications/initialized'))
    send(dict(jsonrpc='2.0',id=2,method='tools/list',params={}))
    listing=receive(2)
    tools=listing.get('tools',[])
    selected=[t['name'] for t in tools if t['name'] in ('open_binary','binary_session','inspect_artifact','inspect_python_pyc','extract_artifact')]
    result=dict(server=initialized.get('serverInfo'),protocol=initialized.get('protocolVersion'),tool_count=len(tools),selected_tools=selected)
    print(json.dumps(result,ensure_ascii=False,indent=2))
    target=pathlib.Path(__file__).resolve().parents[1]/'analysis/rea-install-verification.json'
    target.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
finally:
    process.stdin.close()
    try: process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.terminate(); process.wait(timeout=5)
