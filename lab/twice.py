"""Only here: lines found twice, words cut in pieces, pictures left over."""
import sys, glob; sys.path[:0]=['/home/claude/deskmemory']
from PIL import Image
from deskmemory import textlines as X
tot=[0,0,0,0]
for f in sorted(glob.glob('/tmp/lab/zh/shots/*.png')+glob.glob('/tmp/lab/zh/win/*@*.webp')):
    if 'sheet-' in f: continue
    img=Image.open(f).convert('RGB'); lines,pics=X.find(img); two=[(a,b) for i,a in enumerate(lines) for b in lines[:i] if X._middle_in(a,b) or X._middle_in(b,a)]
    area=sum((q[2]-q[0])*(q[3]-q[1]) for q in pics)/(img.width*img.height); tot=[a+b for a,b in zip(tot,(len(lines),len(two),len(pics),area))]
    if two or pics: print(f"{f.split('/')[-1]:<30}{len(lines):>4} lines, {len(two):>3} twice, {len(pics):>3} pictures, {100*area:.1f}% of the screen", two[:2] if '-v' in sys.argv else '')
print('all',tot)
