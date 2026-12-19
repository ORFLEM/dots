#!/usr/bin/env python3
"""Publish a synthetic count; zero hides only the 1.1 test widget."""
import argparse, json, os, tempfile
from pathlib import Path
p=argparse.ArgumentParser(description=__doc__)
p.add_argument("count", type=int, choices=range(100), metavar="0..99")
number=p.parse_args().count
uuid=json.loads(Path(__file__).with_name("manifest.json").read_text())["uuid"]
state=Path(os.environ.get("XDG_STATE_HOME",""))
if not state.is_absolute(): state=Path.home()/".local/state"
root=state/"JES/plugin-bar"
root.mkdir(parents=True, mode=0o700, exist_ok=True)
with tempfile.NamedTemporaryFile(dir=root,mode="w",encoding="utf-8",delete=False) as out:
    temp=Path(out.name)
    json.dump({"widgets":{"live-demo":{"text":str(number),"icon":"󰕓","visible":number>0}}},out)
try:temp.replace(root/f"{uuid}.json")
finally:temp.unlink(missing_ok=True)
