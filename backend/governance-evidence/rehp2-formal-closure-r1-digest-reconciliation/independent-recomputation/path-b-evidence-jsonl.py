json_in=[
 ('od94-pr-312', r'C:\Projects\atomic-ai-studio\AtomicAIStudio\backend\governance-evidence\rehp2-publication-r4-requalification\provider\governance\evidence-backend-312.jsonl'),
 ('od94-pr-314', r'C:\Projects\atomic-ai-studio\AtomicAIStudio\backend\governance-evidence\rehp2-publication-r4-requalification\provider\governance\evidence-backend-314.jsonl'),
 ('od97-mm-312', r'C:\Users\gwart\AppData\Local\Temp\od97\artifacts\16685961722\evidence-backend-312.jsonl'),
 ('od97-mm-314', r'C:\Users\gwart\AppData\Local\Temp\od97\artifacts\16685848240\evidence-backend-314.jsonl'),
]
# PATH B: independent implementation - parse governance-evidence JSONL collection records
import hashlib, json, sys
def h_lines(ids_sorted_or_not):
    buf=bytearray()
    for i,s in enumerate(ids_sorted_or_not):
        if i: buf+=b'\x0a'
        buf+=s.encode('utf-8')
    d=hashlib.sha256(); d.update(bytes(buf)); return d.hexdigest()
out={}
for tag,p in json_in:
    raw=open(p,'rb').read()
    col=None
    for ln in raw.decode('utf-8').split('\n'):
        ln=ln.strip()
        if not ln: continue
        r=json.loads(ln)
        if r.get('type')=='collection': col=r; break
    ids=col['nodeids']
    srt=sorted(ids, key=lambda s:[ord(c) for c in s])
    assert len(set(ids))==len(ids)
    out[tag]={'file_sha256':hashlib.sha256(raw).hexdigest(),'n':len(ids),'status':col['status'],
              'set':h_lines(srt),'order':h_lines(list(ids)),
              'ser_len_set':sum(len(s.encode())for s in srt)+len(srt)-1,
              'ser_len_ord':sum(len(s.encode())for s in ids)+len(ids)-1}
print(json.dumps(out,indent=1))
