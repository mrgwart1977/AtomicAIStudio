$o = 'D:\pcs6-verify\run\od163'
New-Item -ItemType Directory -Force $o | Out-Null
New-Item -ItemType Directory -Force 'D:\pcs6-verify\run\p3b3' | Out-Null
$h = @{}
Get-ChildItem 'D:\pcs6-verify\src' -Recurse -File | ForEach-Object { $h[$_.FullName] = (Get-FileHash $_.FullName).Hash }
$h | ConvertTo-Json | Out-File "$o\pre-staged-sha.json" -Encoding utf8
$r = @{}
Get-ChildItem 'D:\pcs6-verify\runtime\python312' -Recurse -File | ForEach-Object { $r[$_.FullName.Substring(33)] = (Get-FileHash $_.FullName).Hash }
$r | ConvertTo-Json | Out-File "$o\pre-py312-sha.json" -Encoding utf8
Start-Process 'D:\pcs6-verify\runtime\python312\pythonw.exe' -ArgumentList '"C:\Projects\atomic-ai-studio\.od158-sup\launcher.py"', '"C:\Projects\atomic-ai-studio\.od163-sup\p3b_cfg.json"'
$pv = "import time,json,os,hashlib;s='D:/pcs6-verify/run/od163/p3b/launcher-state.json';term=('EXITED','CANCELLED','DEADLINE','LAUNCH-ERROR','REFUSED-DUPLICATE');any((os.path.exists(s) and json.load(open(s)).get('status') in term) or (time.sleep(30) and False) for _ in iter(int,1));h=lambda t:{os.path.relpath(os.path.join(d,f),t):hashlib.sha256(open(os.path.join(d,f),'rb').read()).hexdigest() for d,_,fs in os.walk(t) for f in fs};json.dump(h('D:/pcs6-verify/src'),open('D:/pcs6-verify/run/od163/post-staged-sha.json','w'));json.dump(h('D:/pcs6-verify/runtime/python312'),open('D:/pcs6-verify/run/od163/post-py312-sha.json','w'))"
Start-Process 'D:\pcs6-verify\runtime\python312\pythonw.exe' -ArgumentList '-c', "`"$pv`""
Write-Host 'OD163 launched - window may be closed'
