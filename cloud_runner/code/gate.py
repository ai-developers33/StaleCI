"""Patch eligibility rules and Git helpers. No module from a replayed project is imported."""
from pathlib import Path
import ast, re, hashlib, subprocess, os, functools, json, time
from collections import defaultdict
ROOT=Path(__file__).resolve().parents[1]
ENV={**os.environ,'LC_ALL':'C','GIT_CONFIG_GLOBAL':os.devnull,'GIT_CONFIG_NOSYSTEM':'1',
    'GIT_AUTHOR_NAME':'Replay','GIT_COMMITTER_NAME':'Replay','GIT_AUTHOR_EMAIL':'replay@example.org',
    'GIT_COMMITTER_EMAIL':'replay@example.org','GIT_AUTHOR_DATE':'2024-01-01T00:00:00Z','GIT_COMMITTER_DATE':'2024-01-01T00:00:00Z'}

def git(root,*cmd,patch=None,ok=True):
    return subprocess.run(['git','-C',str(root),*cmd],input=patch,env=ENV,capture_output=True,check=ok)

def save(root,files):
    for name,source in files.items():
        path=root/name
        if path.is_absolute() and not path.resolve().is_relative_to(root.resolve()):
            raise ValueError(name)
        path.parent.mkdir(exist_ok=True,parents=True)
        path.write_text(source,encoding='utf8')

def snap(root):
    return {q.relative_to(root).as_posix():q.read_text(encoding='utf8') for q in root.rglob('*.py') if '.git' not in q.parts}

def commit(root,state,description):
    for f in set(snap(root))-state.keys():(root/f).unlink()
    save(root,state)
    git(root,'add','-A')
    git(root,'commit','-qm',description,'--allow-empty')
    return git(root,'rev-parse','HEAD').stdout.decode().strip()

def diff(root,x,y,u=3):
    return git(root,'diff','--no-renames','--no-color',f'-U{u}',x,y,'--','*.py').stdout

def apply(root,data):
    if not data:return 'empty'
    r=git(root,'apply','--3way','-',patch=data,ok=False)
    if git(root,'ls-files','--unmerged').stdout:return 'conflict'
    if r.returncode:return 'error'
    return 'noop' if git(root,'diff','--cached','--quiet',ok=False).returncode==0 else 'changed'

def hunks(data):
    """Old-side line numbers. Map an insertion to its left anchor, at least 1. Pad each side by one."""
    spans=set()
    for line in data.decode().splitlines():
        if line.startswith('diff --git '):
            file=line.split(' b/')[-1]
        elif line.startswith('@@ '):
            hit=re.match(r'@@ -(\d+)(?:,(\d+))? \+(\d+)',line)
            start,count,new=hit.groups()
            a=int(start)
            n=int(count or 1)
            if a==n==0:a=int(new)
            spans.update((file,i) for i in range(max(1,a-1),a+max(n,1)+1))
    return spans

def module(source):
    tree=ast.parse(source)
    defs={}; binds=[]
    defrecord=(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)
    for node in tree.body:
        if isinstance(node,defrecord):
            defs[node.name]=node
            if isinstance(node,ast.ClassDef):
                for method in node.body:
                    if isinstance(method,(ast.FunctionDef,ast.AsyncFunctionDef)):
                        defs[node.name+'.'+method.name]=method
        else:binds.append(ast.dump(node,include_attributes=False))
    rows={}
    for name,node in defs.items():
        calls=set();dyn=False
        for part in ast.walk(node):
            if not isinstance(part,ast.Call):continue
            f=part.func
            if isinstance(f,ast.Name):
                if f.id=='getattr':dyn=True
                calls.add(f.id)
            elif isinstance(f,ast.Attribute):calls.add(f.attr)
            else:dyn=True
        rows[name]=(ast.dump(node,include_attributes=False),calls,dyn)
    return rows,tuple(binds)

@functools.lru_cache(maxsize=640)
def cached_module(source):
    return module(source)

def structure(base,patched,tip,cache=False):
    parse=cached_module if cache else module
    def analyze(state):
        symbols={};index=defaultdict(set);bindings={}
        for f,src in state.items():
            rec,b=parse(src);bindings[f]=b
            for n,meta in rec.items():
                symbols[f,n]=meta
                index[n.split('.')[-1]].add((f,n))
        return symbols,index,bindings
    def changes(a,b):return {k for k in set(a)|set(b) if a.get(k)!=b.get(k)}
    def reach(sym,index,seeds,n):
        seen=set(seeds)
        for _ in range(n):
            seen.update({k for s in seen if s in sym for name in sym[s][1] for k in index.get(name,())})
        return seen
    try:
        a,ia,ba=analyze(base);b,ib,bb=analyze(patched);h,ih,bh=analyze(tip)
    except (SyntaxError,ValueError):
        return dict(pre=False,post=False,two=False,extended=False,parse_error=True)
    seeds=changes(a,b)
    changed=changes(a,h)
    patchfiles=changes(base,patched)
    overlap=bool(patchfiles & changes(base,tip))
    fallback=not seeds and overlap
    first=reach(a,ia,seeds,1)
    one=first|reach(b,ib,seeds,1)
    two=reach(a,ia,seeds,2)|reach(b,ib,seeds,2)
    opaque=any(mapping[k][2] for k in two for mapping in (a,b) if k in mapping)
    nonlocal_change=bool(changes(ba,bh) & (patchfiles|{f for f,n in two}))
    return dict(pre=not (fallback or first&changed),post=not (fallback or one&changed),
                two=not (fallback or two&changed),
                extended=not(fallback or two&changed or nonlocal_change or (opaque and changed)),
                parse_error=False)

def screen(root,b,p,h,base,patched,tip,cache=False):
    start=time.perf_counter_ns()
    # Generate both input diffs inside the measured interval for the primary hybrid.
    lp=hunks(diff(root,b,p,0));lh=hunks(diff(root,b,h,0))
    st=structure(base,patched,tip,cache=cache)
    h0=not bool(lp & lh)
    improved=st['post'] and h0
    elapsed=(time.perf_counter_ns()-start)/1e6
    pfiles={k for k in set(patched)|set(base) if base.get(k)!=patched.get(k)}
    hfiles={k for k in set(tip)|set(base) if base.get(k)!=tip.get(k)}
    old=not bool(hunks(diff(root,b,p,3))&lh)
    return {'file':not bool(pfiles&hfiles),'line':h0,**st,'legacy':st['post'] and old,
        'hybrid':improved,'strict':st['extended'] and h0},round(elapsed,4)
