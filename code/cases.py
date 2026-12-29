"""Make self-contained faulty snapshots. Public commands in README."""
from pathlib import Path
import csv, json, subprocess, sys, random
from fixtures import get_repo_specs

ROOT=Path(__file__).resolve().parents[1]
QU = 'bucketsort get_factors max_sublist_sum pascal powerset quicksort rpn_eval shunting_yard sieve to_base next_permutation is_valid_parenthesization'.split()

def bank():
    items=[]
    for repo,spec in get_repo_specs().items():
        for d in spec['defects']:
            files=spec['files'].copy()
            files[d['file']]=files[d['file']].replace(d['bug_old'],d['bug_new'],1)
            items.append(dict(repo=repo,files=files,d=d,correct=spec['files'][d['file']]))
    q=json.loads((ROOT/'data/quix/sources.json').read_text())
    for n in QU:
        src=q['python_programs/'+n+'.py']
        cases=[json.loads(x) for x in q['json_testcases/'+n+'.json'].splitlines() if x.strip()]
        tests="import unittest\nfrom solution import "+n+"\n\nclass Cases(unittest.TestCase):\n"
        for i,(args,expected) in enumerate(cases):
            tests+=f'    def test_{i:02d}(self):\n        self.assertEqual({n}(*{args!r}), {expected!r})\n'
        d={'id':'qb_'+n,'file':'solution.py','symbol':n,'callee_shift':None}
        items.append(dict(repo='quixbugs',files={'solution.py':src,'test_suite.py':tests},
                          d=d,correct=q['correct_python_programs/'+n+'.py']))
    return items

def ordered(batch):
    seq=bank()
    random.Random(78100+ord(batch)).shuffle(seq)
    return {f'case_{i:02d}':row for i,row in enumerate(seq,1)}

def init_tasks(dest,batch):
    dest=Path(dest)
    for key,t in ordered(batch).items():
        p=dest/key
        p.mkdir(parents=True,exist_ok=False)
        for f,content in t['files'].items():(p/f).write_text(content)
        r=subprocess.run([sys.executable,'-B','-m','unittest','-v','test_suite.py'],cwd=p,capture_output=True,text=True,timeout=8)
        (p/'failure.log').write_text(r.stderr)
        if r.returncode==0:print('Unexpected green',key,t['d']['id'])
    print('Prepared',len(ordered(batch)),batch)
if __name__=='__main__':init_tasks(sys.argv[1],sys.argv[2])
