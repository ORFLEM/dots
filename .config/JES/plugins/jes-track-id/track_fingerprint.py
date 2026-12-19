"""Local landmark index. It does not import network clients or retain PCM."""
import collections
import itertools
from pathlib import Path
import subprocess
import sys

RATE, FFT, HOP = 11025, 1024, 256
BANDS = (8, 24, 45, 80, 135, 223, 370)
SPAN = 30
MAX_SECONDS = 7200

def np_module():
    sibling = Path(__file__).with_name("numpy-site")
    if sibling.is_dir() and str(sibling) not in sys.path:
        sys.path.insert(0,str(sibling))
    import numpy as np
    return np

def schema(db):
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript("""
    CREATE TABLE IF NOT EXISTS fp_recording(
      id INTEGER PRIMARY KEY, path TEXT UNIQUE NOT NULL, stamp INTEGER NOT NULL,
      size INTEGER NOT NULL, artist TEXT NOT NULL, title TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS fp_landmark(
      h INTEGER NOT NULL, id INTEGER NOT NULL REFERENCES fp_recording(id) ON DELETE CASCADE,
      t INTEGER NOT NULL, PRIMARY KEY(h,id,t)
    ) WITHOUT ROWID;
    CREATE INDEX IF NOT EXISTS fp_recording_landmarks ON fp_landmark(id);
    CREATE TABLE IF NOT EXISTS fp_history_path(
      key TEXT PRIMARY KEY, path TEXT NOT NULL
    );
    """)

def peaks(pcm, np):
    if pcm.size < FFT:
        return []
    windows=np.lib.stride_tricks.sliding_window_view(pcm, FFT)[::HOP]
    p=np.abs(np.fft.rfft(windows * np.hanning(FFT), axis=1))
    found=[[] for _ in range(len(p))]
    for lo,hi in zip(BANDS,BANDS[1:]):
        area=p[:,lo:hi]
        k=area.argmax(axis=1)
        vals=area[np.arange(len(p)), k]
        # Only band peaks louder than their two neighbours in time, and clearly above
        # the local band floor. Prefer onset landmarks over steady-tone noise.
        maxima=(vals[1:-1]>=vals[:-2]) & (vals[1:-1]>vals[2:]) & (vals[1:-1]>50)
        for t in (np.nonzero(maxima)[0]+1):
            band=area[t]
            if vals[t]>3.5*np.median(band):
                found[t].append(int(k[t])+lo)
    return found

def landmarks(pcm, np):
    pp=peaks(pcm,np)
    for t, here in enumerate(pp):
        if not here:
            continue
        for f in here:
            n=0
            for dt in range(5,min(SPAN+1,len(pp)-t)):
                for f2 in pp[t+dt]:
                    # 1 bin = about 11 Hz at this FFT size.
                    h=(f<<15)|(f2<<6)|dt
                    yield h,t
                    n+=1
                    if n>=10:
                        break
                if n>=10:
                    break

def fingerprints(ffmpeg,path,seconds=MAX_SECONDS):
    np=np_module()
    args=[ffmpeg,"-nostdin","-v","error","-protocol_whitelist","file,pipe",
          "-i",str(path),"-vn","-t",str(seconds),"-ac","1","-ar",str(RATE),"-f","s16le","-"]
    with subprocess.Popen(args,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL) as p:
        step=1100*HOP
        lead=HOP*3
        ahead=FFT+HOP*(SPAN+4)
        buf=p.stdout.read(2*(step+ahead))
        offset=0
        try:
            while buf:
                final=len(buf)<2*(step+ahead+(lead if offset else 0))
                old_lead=lead if offset else 0
                pcm=np.frombuffer(buf,dtype="<i2")
                for h,t in landmarks(pcm,np):
                    rel=t*HOP-old_lead
                    if rel>=0 and (final or rel<step):
                        yield h,(offset+rel)//HOP
                if final:
                    break
                take=2*(old_lead+step-lead)
                buf=buf[take:]+p.stdout.read(2*step)
                offset+=step
            if p.wait(timeout=5):
                raise ValueError("Не удалось декодировать файл.")
        finally:
            if p.poll() is None:
                p.kill()
                p.wait()

def add(db,ffmpeg,path,artist,title):
    stat=path.stat()
    old=db.execute("SELECT id,stamp,size FROM fp_recording WHERE path=?",(str(path),)).fetchone()
    if old and old[1:]==(stat.st_mtime_ns,stat.st_size):
        return "unchanged"
    cur=db.execute("""INSERT INTO fp_recording(path,stamp,size,artist,title) VALUES(?,?,?,?,?)
      ON CONFLICT(path) DO UPDATE SET stamp=excluded.stamp,size=excluded.size,artist=excluded.artist,title=excluded.title
      RETURNING id""",(str(path),stat.st_mtime_ns,stat.st_size,artist,title))
    rid=cur.fetchone()[0]
    cur.close()
    db.execute("DELETE FROM fp_landmark WHERE id=?",(rid,))
    db.executemany("INSERT OR IGNORE INTO fp_landmark(h,id,t) VALUES(?,?,?)",
                   ((h,rid,t) for h,t in fingerprints(ffmpeg,path)))
    if not db.execute("SELECT 1 FROM fp_landmark WHERE id=? LIMIT 1",(rid,)).fetchone():
        raise ValueError("Нет достаточно выраженных звуковых ориентиров.")
    return "indexed"

def match(db, ffmpeg, clip, seconds):
    by_hash=collections.defaultdict(set)
    for h,t in fingerprints(ffmpeg,clip,seconds):
        for d in (-1,0,1):
            by_hash[h+d].add(t)
    votes=collections.defaultdict(set)
    for h,times in by_hash.items():
        rows=db.execute("SELECT id,t FROM fp_landmark WHERE h=? LIMIT 129",(h,)).fetchall()
        if len(rows)>128 or len(times)>12:
            continue
        for rid,pos in rows:
            for t in times:
                votes[rid,pos-t].add(t)
    best={}
    for (rid,delta), points in votes.items():
        if len(points)<6:
            continue
        pts=points | votes.get((rid,delta-1),set()) | votes.get((rid,delta+1),set())
        if len(pts)<16 or max(pts)-min(pts)<int(RATE/HOP*2.0):
            continue
        if len(pts)>best.get(rid,(0,0))[0]:
            best[rid]=len(pts),delta
    ranked=sorted(((score,rid,d) for rid,(score,d) in best.items()),reverse=True)
    live=[]
    for score,rid,delta in ranked:
        path,stamp,size,artist,title=db.execute(
            "SELECT path,stamp,size,artist,title FROM fp_recording WHERE id=?",(rid,)).fetchone()
        try:
            p=Path(path).stat()
            if (p.st_mtime_ns,p.st_size)!=(stamp,size):
                continue
        except OSError:
            continue
        live.append((score,artist,title,path,delta))
        if len(live)==2:
            break
    if not live:
        return None
    score,a,t,p,d=live[0]
    if len(live)>1 and live[1][0]*1.35>=score:
        return None  # don't guess between different files with comparable votes
    return {"artist":a,"title":t,"path":p,"aligned_frames":score,"offset_s":round(d*HOP/RATE,2)}

