import unittest,tempfile
from pathlib import Path
from gate import hunks,structure,git,commit
from experiment import evaluate
from scenarios import probes,agent_cases,controlled
from preflight import decision
class PolicyTests(unittest.TestCase):
    def test_anchor(self):
        def span(at):
            return hunks(b'diff --git a/x.py b/x.py\n@@ -'+at+b' +1 @@\n')
        self.assertEqual(span(b'0,0'),{('x.py',1),('x.py',2)})
        self.assertEqual(span(b'5,0'),span(b'5'))
        self.assertEqual(span(b'5,2'),{('x.py',i) for i in range(4,8)})
    def test_parse_failure(self):
        self.assertFalse(structure({}, {'a.py':'def bad(('},{})['post'])
    def test_no_seed(self):
        self.assertFalse(structure({'a.py':'n=1'}, {'a.py':'n=2'},{'a.py':'n=3'})['post'])
    def test_probe_pairs(self):
        for job in probes():
            m,a,h,p=job
            st=structure(a,p,h[-1])
            self.assertEqual(st['post'],m['task']!='direct')
            self.assertEqual(st['two'],m['task'] not in ('direct','two_hop'))
            self.assertFalse(st['extended'])
    def test_global_counterexample(self):
        job=next(j for j in probes() if j[0]['task']=='constant' and j[0]['mode']=='changed')
        x=evaluate(job)
        self.assertEqual((x['label'],x['hybrid'],x['strict']),('new_failure',1,0))
        self.assertTrue(x['new_ids'].endswith('test_plain'))
    def test_clean_stale(self):
        x=evaluate(next(j for j in agent_cases() if j[0]['k'] and j[0]['mode']=='R3'))
        self.assertEqual((x['label'],x['file'],x['hybrid']),('green',0,1))
    def test_conflict(self):
        x=evaluate(next(j for j in agent_cases() if j[0]['mode']=='R6'))
        self.assertEqual((x['label'],x['after'],x['post'],x['hybrid']),('conflict','not_run',1,0))
    def test_unrelated_failure(self):
        x=evaluate(next(j for j in agent_cases() if j[0]['mode']=='other_failure'))
        self.assertEqual((x['label'],x['new_ids'],x['target_removed']),('unresolved','',1))
    def test_gate_cli_read_only(self):
        _,a,h,p=next(j for j in probes() if j[0]['task']=='constant' and j[0]['mode']=='changed')
        with tempfile.TemporaryDirectory() as tmp:
            r=Path(tmp);git(r,'init','-q')
            b=commit(r,a,'b');q=commit(r,p,'p')
            git(r,'checkout','--detach','-q',b)
            t=commit(r,h[-1],'t')
            self.assertEqual(decision(r,b,q,t)['decision'],'sandbox_and_retest')
            self.assertEqual(decision(r,b,q,t,True)['decision'],'review')
            self.assertEqual(git(r,'status','--porcelain').stdout,b'')
            self.assertEqual(git(r,'rev-parse','HEAD').stdout.decode().strip(),t)
    def test_workload_size(self):
        self.assertEqual(sum(1 for _ in controlled()),2232)
        self.assertEqual(sum(1 for _ in agent_cases()),4308)

if __name__=='__main__':unittest.main()
