json_in=[
 ('od93-314', r'C:\Projects\atomic-ai-studio\AtomicAIStudio\backend\governance-evidence\rehp2-publication-r3-recovery\collected-314.txt'),
 ('od93-312', r'C:\Projects\atomic-ai-studio\AtomicAIStudio\backend\governance-evidence\rehp2-publication-r3-recovery\collected-312.txt'),
 ('od96-314', r'C:\Projects\atomic-ai-studio\AtomicAIStudio\backend\governance-evidence\rehp2-publication-r6-prospective-qualification\collected-314.txt'),
 ('od96-312', r'C:\Projects\atomic-ai-studio\AtomicAIStudio\backend\governance-evidence\rehp2-publication-r6-prospective-qualification\collected-312.txt'),
]
# PATH A: parse collection .txt files; recipe = LF-joined, UTF-8, no trailing newline
import hashlib, sys
def recipe_set(ids):
    assert len(ids)==len(set(ids)), 'duplicate identities'
    return hashlib.sha256('\n'.join(sorted(ids)).encode('utf-8')).hexdigest()
def recipe_order(ids):
    assert len(ids)==len(set(ids))
    return hashlib.sha256('\n'.join(ids).encode('utf-8')).hexdigest()
out={}
for tag,p in json_in:
    raw=open(p,'rb').read()
    ids=[l for l in raw.decode('utf-8').splitlines() if l]
    out[tag]={'file_sha256':hashlib.sha256(raw).hexdigest(),'n':len(ids),'dupes':len(ids)-len(set(ids)),
              'set_bytes':len('\n'.join(sorted(ids)).encode('utf-8')),
              'order_bytes':len('\n'.join(ids).encode('utf-8')),
              'set':recipe_set(ids),'order':recipe_order(ids)}
import json; print(json.dumps(out,indent=1))
