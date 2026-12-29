"""Rebuild pinned public Python trees, then reconstruct and actually apply each patch."""
import argparse, csv, tempfile, time, hashlib, json, urllib.request, concurrent.futures as cf
from pathlib import Path
from gate import ROOT,git,apply,commit,diff,snap,screen

def oid(raw):
    return hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest()

def sources(manifest,cache):
    cache.mkdir(parents=True,exist_ok=True)
    for rev,row in manifest['trees'].items():
        for f,h in row['blobs'].items():
            target=cache/h
            if not target.is_file():
                url='https://raw.githubusercontent.com/'+row['repo']+'/'+rev+'/'+f
                raw=urllib.request.urlopen(url,timeout=90).read()
                assert oid(raw)==h,url
                target.write_bytes(raw)
            assert oid(target.read_bytes())==h,f

def pair(row):
    def read(key):
        tree=M['trees'][row[key]]
        assert row['repo']==tree['repo']
        return {f:(args.cache/h).read_bytes().decode() for f,h in tree['blobs'].items()}
    a,p,l=map(read,('base','patch','later'))
    with tempfile.TemporaryDirectory() as tmp:
        r=Path(tmp);git(r,'init','-q')
        b=commit(r,a,'parent')
        t=commit(r,p,'historical patch')
        u=commit(r,l,'later source snapshot')
        intervention=diff(r,t,u);candidate=diff(r,b,t)
        git(r,'checkout','-q','--detach',b)
        stage=apply(r,intervention)
        out={**row,'rebuild':stage,'effect':'not_tested'}
        if stage in ('error','conflict','empty'):return out
        tip=snap(r)
        h=commit(r,tip,'reconstructed concurrent tip')
        ans,ms=screen(r,b,t,h,a,p,tip,cache=True)
        check=git(r,'apply','--check','--3way','-',patch=candidate,ok=False)
        outcome=apply(r,candidate)
        final=snap(r) if outcome in ('changed','noop') else {}
        out.update(effect=outcome,check_exit=check.returncode,equals_later=final==l,gate_ms=ms,**ans)
        return out

if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('--cache',type=Path,default=ROOT/'oss'/'objects')
    ap.add_argument('--out',type=Path,default=ROOT/'out')
    ap.add_argument('--workers',type=int,default=2)
    args=ap.parse_args();args.out.mkdir(exist_ok=True,parents=True)
    M=json.loads((ROOT/'oss/manifest.json').read_text())
    sources(M,args.cache)
    with cf.ThreadPoolExecutor(args.workers) as pool:
        rows=list(pool.map(pair,M['pairs']))
    with (args.out/'oss.csv').open('w',newline='') as f:
        w=csv.DictWriter(f,list(dict.fromkeys(k for row in rows for k in row)))
        w.writeheader();w.writerows(rows)
    from collections import Counter
    print('Reconstruction and application',Counter((r['rebuild'],r['effect']) for r in rows))
