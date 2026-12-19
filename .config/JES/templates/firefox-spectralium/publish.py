import os, re, json, pathlib, tempfile, subprocess, fcntl
d=pathlib.Path.home() / '.local/share/firefox-spectralium/pywalfox-live'
cache=d/'cache/wal'
path=pathlib.Path(os.environ.get('JES_THEME_FILE',d.parent/'clean-profile/chrome/spectralium.css'))
source=path.read_text()
p=dict(re.findall(r'--jes-([a-z0-9-]+):\s*(#[\da-fA-F]{6})\s*;',source))
assert all(key in p for key in ('bg1','bg2','text','accent','selection','selection-ink'))
mode=os.environ.get('JES_THEME_MODE')
if mode not in ('dark','light'):
 r,g,b=(int(p['bg1'][i:i+2],16) for i in (1,3,5))
 mode='light' if r*.2126+g*.7152+b*.0722>128 else 'dark'
# Pywalfox's Light and Dark defaults select different slots for the same roles.
keys=['bg2','accent','selection','selection','accent','bg1','selection','text','bg1','accent','selection','accent','accent','bg1','selection','text']
if mode=='light':
 keys[0]='text'    # Used as focused text by the Light default.
 keys[7]='bg2'
palette={'wallpaper':'','special':{'background':p['bg1'],'foreground':p['text'],'cursor':p['accent']},'colors':{f'color{i}':p[k] for i,k in enumerate(keys)}}
with (d/'publish.lock').open('a') as lock:
 fcntl.flock(lock,fcntl.LOCK_EX)
 with tempfile.NamedTemporaryFile(dir=cache,delete=False,mode='w') as f:
  json.dump(palette,f); tmp=f.name
 os.replace(tmp,cache/'colors.json')
 # Persist mode even if Firefox is closed. On connection Pywalfox loads it.
 subprocess.run([d/'host',mode],check=True,stdout=subprocess.DEVNULL,timeout=5)
 subprocess.run([d/'host','update'],check=True,stdout=subprocess.DEVNULL,timeout=5)
