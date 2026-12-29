"""Reconstruct the original workload, the paired agent replays and additional perturbations."""
import random, tempfile, json, ast
from pathlib import Path
from cases import bank,ROOT,ordered
from fixtures import synthesize_agent_patch
from fixtures import CHURN_PROFILES,sample_from_dict
from fixtures import inject_llm_patch_noise,build_boundary_repo
from gate import snap

BANK=bank()
BY_ID={t['d']['id']:t for t in BANK}
BY_REPO={name:[t for t in BANK if t['repo']==name] for name in ('ledgerflow','routemesh','schedcore','queryvault')}
GROUPS=[('calibration',8,24,1100),('validation',4,24,1200),('variance',6,24,1300),
        ('primary_test',18,36,1400),('transport_test',18,36,1500)]
STYLES=['minimal','defensive_guard','refactor_broad']
NOISE=['clean_minimal','docstring_comment','import_churn','helper_and_format','combined_noisy']
REPOS=list(BY_REPO)
def schedule():
    for split,n,count,seed in GROUPS:
        pair=REPOS[2:] if split=='transport_test' else REPOS[:2]
        for s in range(n):
            rng=random.Random(seed+s*1009)
            for i in range(count):
                pool=BY_REPO[pair[(s+i)%2]]
                t=pool[i%6];ch=['low_churn','med_churn','high_churn'][(i//6)%3]
                profile=CHURN_PROFILES[ch]
                k=sample_from_dict(rng,profile['k_probs'])
                ev=sample_from_dict(rng,profile[f'evo_probs_k{k}']) if k else 'R1_ORTHOGONAL'
                if ev.startswith('R5') and not t['d']['callee_shift']:
                    t=rng.choice([x for x in pool if x['d']['callee_shift']])
                yield split,s,i,t,STYLES[(s+i//12)%3],ch,k,ev[:2],seed+s*1000+i

def shifted(t,ev,k,seed,noise=None,i=0):
    base=t['files'].copy();d=t['d'];f=d['file'];correct=t['correct']
    if noise:
        correct=('# Module header\n# Copyright 2026\n# Standard library imports\n\n'+correct.rstrip()+
                 '\n\n# End of core symbols\n# Footer marker\n')
        base[f]=correct.replace(d['bug_old'],d['bug_new'],1)
    tip=base.copy();steps=[]
    for step in range(1,k+1):
        if step!=k or ev=='R1':
            tip['config.py']+=f'BUILD_REV_{step} = {step if noise else seed+step}\n'
        elif ev=='R2':tip[f]=correct
        elif ev=='R3':
            _,a,b=d['same_file_ortho'];tip[f]=tip[f].replace(a,b,1)
            if noise:
                tip[f]=('import os  # dev import\n'+tip[f] if i%2==0 else
                        tip[f].rstrip()+'\ndef _dev_helper_hook():\n    return True\n')
        elif ev=='R4':
            a=d['bug_new'];indent=a[:len(a)-len(a.lstrip())]
            tip[f]=tip[f].replace(a,indent+'_wip_guard = True\n'+a,1)
        elif ev=='R5':
            a,b=d['callee_shift'];g=d['callee_file'];tip[g]=tip[g].replace(a,b,1)
        elif ev=='R6':
            a=d['bug_new'];tip[f]=tip[f].replace(a,a+'  # TODO: review edge case',1)
        else:raise KeyError(ev)
        steps.append(tip.copy())
    return base,steps,correct

def record(split,s,i,t,style,ch,k,ev,base,steps,patched,family,agent=''):
    return dict(split=split,session=s,index=i,repo=t['repo'],task=t['d']['id'],style=style,
        churn=ch,k=k,mode=ev,family=family,agent=agent),base,steps,patched

def controlled():
    for split,s,i,t,style,ch,k,ev,seed in schedule():
        base,steps,correct=shifted(t,ev,k,seed)
        d=t['d'];patched={**base,d['file']:synthesize_agent_patch(correct,d,style)}
        yield record(split,s,i,t,style,ch,k,ev,base,steps,patched,'controlled')
    for noise in NOISE:
        rng=random.Random(20270215);profile=CHURN_PROFILES['med_churn']
        for i in range(72):
            t=BY_REPO[REPOS[2+i%2]][(i//2)%6];d=t['d']
            k=sample_from_dict(rng,profile['k_probs'])
            ev=sample_from_dict(rng,profile[f'evo_probs_k{k}'])[:2] if k else 'R1'
            if ev=='R5' and not d['callee_shift']:ev='R3'
            base,steps,correct=shifted(t,ev,k,0,noise,i)
            patched={**base,d['file']:inject_llm_patch_noise(correct,d,noise)}
            yield record('noise',i//36,i,t,noise,'med_churn',k,ev,base,steps,patched,'noise')
    for m,ev in enumerate(['R7_TWO_HOP','R8_DYNAMIC_DISPATCH','R1_ORTHO_2HOP','R3_SIBLING_2HOP']):
        with tempfile.TemporaryDirectory() as tmp:
            build_boundary_repo(Path(tmp),ev);base=snap(Path(tmp))
        f='pkg/entry.py';patched=base.copy();tip=base.copy();g='tests/test_pipeline.py'
        if m==1:
            patched[f]=base[f].replace('return payload','return f"EVT:{HANDLERS[kind](payload)}"')
            tip['pkg/dispatch.py']=base['pkg/dispatch.py'].replace('.lower()', '.upper()')
            tip[g]=base[g].replace('"hello"','"HELLO"')
        else:
            patched[f]=base[f].replace('return f"BAD-{user}"','return f"OK|{build_record(user, role)}"')
            if m==0:
                tip['pkg/codec.py']=base['pkg/codec.py'].replace('}:{','}/{')
                tip[g]=base[g].replace('"alice:admin"','"alice/admin"')
            if m==2:tip['pkg/service.py']=base['pkg/service.py'].replace('x + 1','x + 10')
            if m==3:tip[f]=base[f].replace('v * 2','v * 3')
        for rep in range(36):
            yield record('boundary',m,rep,{'repo':'boundary','d':{'id':ev}},'fixed','none',1,ev,
                         base,[tip],patched,'boundary')

def variants(t):
    """Additional fixed tests: mutations use source locations, never agent patch content."""
    base=t['files'];d=t['d'];f=d['file']
    if t['repo']=='quixbugs':
        yield 'independent',{**base,'config.py':'VERBOSE = False\n'}
        yield 'other_symbol',{**base,f:base[f]+'\n\ndef module_version():\n    return 2\n'}
        yield 'developer_fix',{**base,f:t['correct']}
        yield 'header',{**base,f:'# Licensed source\n'+base[f]}
        yield 'comment',{**base,f:base[f].replace('):\n','):  # review\n',1)}
        tree=ast.parse(base[f]);node=next(x for x in tree.body if isinstance(x,ast.FunctionDef))
        rows=base[f].splitlines(keepends=True);j=node.body[0].lineno-1
        rows[j]='    _local_marker = 1\n'+rows[j]
        yield 'local_edit',{**base,f:''.join(rows)}
    else:
        yield 'header',{**base,f:'# Copyright notice updated\n'+base[f]}
        # Unrelated failing method is present on both sides of the patch comparison.
        yield 'other_failure',{**base,'test_suite.py':base['test_suite.py']+
              '\nclass OtherChange(unittest.TestCase):\n    def test_other_change(self):\n        self.assertEqual(2, 3)\n'}
        if d['callee_shift']:
            g=d['callee_file'];n=d['callee_symbol']
            lines=base[g].splitlines(keepends=True)
            fn=next(x for x in ast.parse(base[g]).body if isinstance(x,ast.FunctionDef) and x.name==n)
            lines.insert(fn.body[0].lineno-1,'    """Shared contract, unchanged implementation."""\n')
            yield 'neutral_callee',{**base,g:''.join(lines)}
            alt=base[g].replace(*d['callee_shift'],1)
            name=g[:-3]
            yield 'rebound_import',{**base,'alternate.py':alt,f:base[f].replace('from '+name+' import ','from alternate import ',1)}

def agent_cases():
    data=json.loads((ROOT/'agents'/'candidates.json').read_text())
    for ag in 'ABC':
        def candidate(t):
            return {**t['files'],**data[ag][t['d']['id']]['sources']}
        for split,s,i,t,style,ch,k,ev,seed in schedule():
            if not split.endswith('_test'):continue
            base,steps,_=shifted(t,ev,k,seed)
            yield record(split,s,i,t,'live',ch,k,ev,base,steps,candidate(t),'agent',ag)
        for i,t in enumerate(BANK):
            for ev,tip in variants(t):
                assert tip!=t['files']
                yield record('quix' if i>=24 else 'stress',0,i,t,'live','none',1,ev,
                             t['files'],[tip],candidate(t),'external' if i>=24 else 'stress',ag)

def probes():
    for wiring in ['direct','constant','rebind','two_hop','dynamic']:
        for changed in [False,True]:
            fmt='def encode(x):\n    return "ok:" + x\n'
            base={'codec.py':fmt}
            imp='from codec import encode'
            call='encode(value.strip())'
            if wiring=='constant':base['codec.py']='SEP = ":"\n\ndef encode(x):\n    return "ok" + SEP + x\n'
            if wiring=='two_hop':
                base['service.py']='from codec import encode\n\ndef wrap(x):\n    return encode(x)\n'
                imp='from service import wrap';call='wrap(value.strip())'
            if wiring=='dynamic':
                base['codec.py']+='\nROUTES = {"key": encode}\n'
                imp='from codec import ROUTES';call='ROUTES["key"](value.strip())'
            base['client.py']=imp+'\n'+'\n'*7+'def name(value):\n    return "ok:" + value\n'
            base['test_suite.py']=('import unittest\nfrom client import name\nclass Case(unittest.TestCase):\n'
                '    def test_plain(self):\n        self.assertEqual(name("abc"),"ok:abc")\n'
                '    def test_trim(self):\n        self.assertEqual(name(" abc "),"ok:abc")\n')
            p={**base,'client.py':base['client.py'].replace('"ok:" + value',call)}
            tip=base.copy()
            if wiring=='rebind':
                tip['other.py']=fmt.replace('ok:','ok/') if changed else fmt
                tip['client.py']=base['client.py'].replace('from codec','from other')
            elif wiring=='constant':
                tip['codec.py']=base['codec.py'].replace('":"','"/"') if changed else base['codec.py']+'\nREV = 2\n'
            else:
                tip['codec.py']=base['codec.py'].replace('ok:','ok/') if changed else base['codec.py'].replace('return','"""Same format."""\n    return')
            yield record('probe',0,int(changed),{'repo':'probe','d':{'id':wiring}},'fixed','none',1,
                         'changed' if changed else 'benign',base,[tip],p,'probe')
