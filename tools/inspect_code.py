"""Extract marshalled code objects as static evidence; never import target modules."""
import dis, json, marshal, pathlib, re, struct, types, zlib

root=pathlib.Path(__file__).resolve().parents[1]/'analysis'
archive=(root/'extracted/PYZ.pyz').read_bytes()
toc=marshal.loads(archive[struct.unpack('!I',archive[8:12])[0]:])
toc=dict(toc)
(root/'modules.json').write_text(json.dumps(list(toc),ensure_ascii=False,indent=2),encoding='utf8')
print('MODULES',len(toc))
selected=[]
for name, (kind, pos, size) in toc.items():
    if '.' not in name:
        selected.append(name)
print('TOP LEVEL',selected)
out=root/'code'
out.mkdir(exist_ok=True)
def walk(code):
    yield code
    for value in code.co_consts:
        if isinstance(value,types.CodeType): yield from walk(value)
for name in ['main']+selected+[n for n in toc if n.startswith('llm_ocr.')]:
    if name=='main':
        blob=(root/'extracted/main').read_bytes()
    else:
        kind,pos,size=toc[name]
        if not size: continue
        blob=zlib.decompress(archive[pos:pos+size])
    try:
        code=marshal.loads(blob)
    except Exception as exc:
        print(name,str(exc)); continue
    if not isinstance(code,types.CodeType): continue
    records=[]
    for c in walk(code):
        records.append(dict(function=c.co_qualname,line=c.co_firstlineno,args=c.co_varnames[:c.co_argcount],names=c.co_names,strings=[v for v in c.co_consts if isinstance(v,str)],constants=[repr(v) for v in c.co_consts if not isinstance(v,(str,types.CodeType))]))
    (out/(name+'.json')).write_text(json.dumps(records,ensure_ascii=False,indent=2),encoding='utf8')
    # Foreign-version disassembly must not be used as evidence: names/constants only.
    if name not in ('main',):
        (out/(name+'.marshal')).write_bytes(blob)
print('STATIC EVIDENCE',out)
