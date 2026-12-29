"""Read-only demonstration for a trusted, local Git repository. Never executes project code."""
import argparse,json,re,subprocess,sys
from pathlib import Path
from gate import git,screen

def decision(repository,base,candidate,tip,strict=False):
    def oid(ref):
        return git(repository,'rev-parse','--verify','--end-of-options',ref+'^{commit}').stdout.decode().strip()
    b,p,h=map(oid,(base,candidate,tip))
    def manual(reason):return dict(decision='review',reason=reason,base=b,candidate=p,tip=h)
    for x in (p,h):
        if git(repository,'merge-base','--is-ancestor',b,x,ok=False).returncode:
            return manual('base is not an ancestor')
        paths=git(repository,'diff','--no-renames','--name-only','-z',b,x).stdout.decode().split('\0')
        if any(f and not f.endswith('.py') for f in paths):return manual('non-Python change')
    def read(rev):
        files={}
        for row in git(repository,'ls-tree','-rz',rev).stdout.split(b'\0'):
            if not row:continue
            head,raw=row.split(b'\t',1)
            f=raw.decode('utf8')
            if not f.endswith('.py'):continue
            if not re.fullmatch('[a-zA-Z0-9_./+-]+',f) or not head.startswith((b'100644 blob ',b'100755 blob ')):
                raise ValueError('unsupported path or mode')
            files[f]=git(repository,'cat-file','blob',head.split()[2].decode()).stdout.decode('utf8')
        return files
    a,c,t=read(b),read(p),read(h)
    if c==a:return manual('no Python content change')
    gates,_=screen(repository,b,p,h,a,c,t)
    rule='strict' if strict else 'hybrid'
    return {**manual('screen passed' if gates[rule] else 'screen blocked'),
            'decision':'sandbox_and_retest' if gates[rule] else 'review','rule':rule,'diagnostics':gates}
if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('repository',type=Path);ap.add_argument('base');ap.add_argument('candidate');ap.add_argument('tip')
    ap.add_argument('--strict',action='store_true')
    try:result=decision(**vars(ap.parse_args()))
    except (ValueError,subprocess.CalledProcessError,OSError) as err:
        result={'decision':'review','reason':type(err).__name__}
    print(json.dumps(result,sort_keys=True,indent=2))
    sys.exit(0 if result['decision']=='sandbox_and_retest' else 2)
