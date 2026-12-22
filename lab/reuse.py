"""How much of the text on a kept screenshot was already on an earlier one? (the made-up office day)"""
import sys, time, random
sys.path[:0]=['/tmp/lab/zh','/home/claude/deskmemory','/home/claude/deskmemory/benchmarks/office-day']
import importlib.util
from collections import Counter, OrderedDict
spec=importlib.util.spec_from_file_location('day','/home/claude/deskmemory/benchmarks/office-day/day.py'); day=importlib.util.module_from_spec(spec); sys.modules['day']=day; spec.loader.exec_module(day)
import screens, textlines as T, hashlib
size,scale=day.SIZES[sys.argv[1] if len(sys.argv)>1 else 'FHD']; hours=float(sys.argv[2]) if len(sys.argv)>2 else 2
spans=day.workday(22,int(9*3600)); desk=screens.Desktop(size,scale); known=OrderedDict(); shown=0; all_=Counter(); new=Counter(); last=None; tf=0; frames=Counter(); start=int(3*3600)
keep=int(sys.argv[3]) if len(sys.argv)>3 else 6000
every=0
for s in spans:
    if s.end<start or s.view is None: continue
    if s.start>start+hours*3600: break
    if s.phase=='video' and s.start%15: continue
    if s.phase=='typing' and s.start-every<5: continue      # the recorder looks every 5 s while typing
    if s.view==last: continue
    last=s.view; every=s.start
    img,_=desk.render(*s.view[:5],clock=f"{9+s.start//3600:02d}:{s.start//60%60:02d}",frame=s.view.frame,unread=s.view.unread,toast=s.view.toast)
    t=time.perf_counter(); lines,big=T.find(img); a=b=0
    for x in lines:
        c=T.cut(img,x)
        if not c or c[3]<.3: continue
        k=hashlib.blake2b(c[0].tobytes()+b"%d %d"%c[0].size,digest_size=16).digest(); w=c[0].width; a+=w
        if k not in known: b+=w; known[k]=1
        known.move_to_end(k)
        while len(known)>keep: known.popitem(last=False)
    tf+=time.perf_counter()-t; frames[s.phase]+=1; all_[s.phase]+=a; new[s.phase]+=b
n=sum(frames.values()); print(f"{sys.argv[1:]}: {n} screenshots, {100*sum(new.values())/sum(all_.values()):.1f}% of the text is new, {1000*tf/n:.0f} ms to find and compare")
for p in frames: print(f"   {p:<12}{frames[p]:>5} screenshots  {100*new[p]/max(1,all_[p]):5.1f}% new")
