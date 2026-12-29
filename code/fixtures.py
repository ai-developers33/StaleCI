"""Legacy fixture data and deterministic manipulations only. No generated control is an agent repair."""
from pathlib import Path
import random
from typing import Dict

def get_repo_specs() -> Dict[str, dict]:
    """Return 4 realistic multi-module Python repositories with 6 real defects each."""
    return {
        "ledgerflow": {
            "role": "primary",
            "domain": "financial_settlement",
            "files": {
                "__init__.py": "",
                "rounding.py": (
                    "def round_cents(amount: float) -> int:\n"
                    "    return int(round(amount * 100))\n\n"
                    "def format_cents(cents: int) -> str:\n"
                    "    return f'{cents / 100:.2f}'\n"
                ),
                "fees.py": (
                    "from rounding import round_cents\n\n"
                    "def compute_fee(amount: float, rate: float = 0.025) -> int:\n"
                    "    if amount <= 0:\n"
                    "        return 0\n"
                    "    return round_cents(amount * rate)\n\n"
                    "def flat_surcharge(tier: str) -> int:\n"
                    "    return 50 if tier == 'express' else 0\n"
                ),
                "tax.py": (
                    "from rounding import round_cents\n\n"
                    "def compute_tax(amount: float, pct: float = 0.08) -> int:\n"
                    "    if amount <= 0:\n"
                    "        return 0\n"
                    "    return round_cents(amount * pct)\n\n"
                    "def is_tax_exempt(code: str) -> bool:\n"
                    "    return code in {'EDU', 'NONPROFIT'}\n"
                ),
                "validator.py": (
                    "def validate_transfer(amount: float, balance: float) -> bool:\n"
                    "    if amount <= 0:\n"
                    "        return False\n"
                    "    return amount <= balance\n\n"
                    "def validate_account_id(acc_id: str) -> bool:\n"
                    "    return bool(acc_id) and acc_id.startswith('ACC-')\n"
                ),
                "reconciler.py": (
                    "from fees import compute_fee\n"
                    "from tax import compute_tax\n"
                    "from rounding import round_cents\n\n"
                    "def net_settlement_cents(amount: float, rate: float = 0.025, tax_pct: float = 0.08) -> int:\n"
                    "    gross = round_cents(amount)\n"
                    "    return gross - compute_fee(amount, rate) - compute_tax(amount, tax_pct)\n\n"
                    "def batch_total(amounts: list) -> int:\n"
                    "    return sum(round_cents(a) for a in amounts if a > 0)\n"
                ),
                "audit.py": (
                    "def make_entry(tx_id: str, cents: int) -> dict:\n"
                    "    return {'tx_id': tx_id, 'cents': cents, 'ok': cents >= 0}\n\n"
                    "def summarize_entries(entries: list) -> int:\n"
                    "    return sum(e['cents'] for e in entries if e.get('ok'))\n"
                ),
                "exporter.py": (
                    "from rounding import format_cents\n\n"
                    "def export_csv_row(tx_id: str, cents: int) -> str:\n"
                    "    return f'{tx_id},{format_cents(cents)}'\n\n"
                    "def csv_header() -> str:\n"
                    "    return 'tx_id,amount'\n"
                ),
                "config.py": (
                    "DEFAULT_CURRENCY = 'USD'\n"
                    "MAX_BATCH_SIZE = 500\n"
                ),
                "test_suite.py": (
                    "import unittest\n"
                    "from rounding import round_cents, format_cents\n"
                    "from fees import compute_fee, flat_surcharge\n"
                    "from tax import compute_tax, is_tax_exempt\n"
                    "from validator import validate_transfer, validate_account_id\n"
                    "from reconciler import net_settlement_cents, batch_total\n"
                    "from audit import make_entry, summarize_entries\n"
                    "from exporter import export_csv_row\n\n"
                    "class TestLedgerFlow(unittest.TestCase):\n"
                    "    def test_fee(self):\n"
                    "        self.assertEqual(compute_fee(100.0, 0.025), 250)\n"
                    "        self.assertEqual(compute_fee(0.0), 0)\n"
                    "    def test_tax(self):\n"
                    "        self.assertEqual(compute_tax(100.0, 0.08), 800)\n"
                    "        self.assertEqual(compute_tax(-5.0), 0)\n"
                    "    def test_validator(self):\n"
                    "        self.assertTrue(validate_transfer(50.0, 50.0))\n"
                    "        self.assertFalse(validate_transfer(60.0, 50.0))\n"
                    "    def test_reconciler(self):\n"
                    "        self.assertEqual(net_settlement_cents(100.0, 0.025, 0.08), 8950)\n"
                    "        self.assertEqual(batch_total([10.0, -2.0, 5.5]), 1550)\n"
                    "    def test_audit(self):\n"
                    "        e1 = make_entry('T1', 500)\n"
                    "        e2 = make_entry('T2', -10)\n"
                    "        self.assertEqual(summarize_entries([e1, e2]), 500)\n"
                    "    def test_exporter(self):\n"
                    "        self.assertEqual(export_csv_row('T1', 1250), 'T1,12.50')\n\n"
                    "if __name__ == '__main__':\n"
                    "    unittest.main()\n"
                ),
            },
            "defects": [
                {
                    "id": "lf_fee_neg",
                    "file": "fees.py",
                    "symbol": "compute_fee",
                    "callee_file": "rounding.py",
                    "callee_symbol": "round_cents",
                    "test_name": "test_fee",
                    "bug_old": "    return round_cents(amount * rate)",
                    "bug_new": "    return round_cents(amount * rate) + 1",
                    "same_file_ortho": ("flat_surcharge", "    return 50 if tier == 'express' else 0", "    return 50 if tier == 'express' else 0  # standard=0"),
                    "same_symbol_edit": ("    if amount <= 0:\n        return 0", "    if amount <= 0 or rate <= 0:\n        return 0"),
                    "callee_shift": ("    return int(round(amount * 100))", "    return int(round(amount * 1000))"),
                },
                {
                    "id": "lf_tax_sign",
                    "file": "tax.py",
                    "symbol": "compute_tax",
                    "callee_file": "rounding.py",
                    "callee_symbol": "round_cents",
                    "test_name": "test_tax",
                    "bug_old": "    if amount <= 0:\n        return 0",
                    "bug_new": "    if amount < 0:\n        return -1",
                    "same_file_ortho": ("is_tax_exempt", "    return code in {'EDU', 'NONPROFIT'}", "    return code in {'EDU', 'NONPROFIT', 'GOV'}"),
                    "same_symbol_edit": ("    return round_cents(amount * pct)", "    return max(0, round_cents(amount * pct))"),
                    "callee_shift": ("    return int(round(amount * 100))", "    return int(round(amount * 1000))"),
                },
                {
                    "id": "lf_val_bound",
                    "file": "validator.py",
                    "symbol": "validate_transfer",
                    "callee_file": None,
                    "callee_symbol": None,
                    "test_name": "test_validator",
                    "bug_old": "    return amount <= balance",
                    "bug_new": "    return amount < balance",
                    "same_file_ortho": ("validate_account_id", "    return bool(acc_id) and acc_id.startswith('ACC-')", "    return bool(acc_id) and acc_id.startswith('ACC-') and len(acc_id) > 4"),
                    "same_symbol_edit": ("    if amount <= 0:\n        return False", "    if amount <= 0 or balance < 0:\n        return False"),
                    "callee_shift": None,
                },
                {
                    "id": "lf_recon_sub",
                    "file": "reconciler.py",
                    "symbol": "net_settlement_cents",
                    "callee_file": "fees.py",
                    "callee_symbol": "compute_fee",
                    "test_name": "test_reconciler",
                    "bug_old": "    return gross - compute_fee(amount, rate) - compute_tax(amount, tax_pct)",
                    "bug_new": "    return gross + compute_fee(amount, rate) - compute_tax(amount, tax_pct)",
                    "same_file_ortho": ("batch_total", "    return sum(round_cents(a) for a in amounts if a > 0)", "    return sum(round_cents(a) for a in amounts if a >= 0)"),
                    "same_symbol_edit": ("    gross = round_cents(amount)", "    gross = round_cents(max(0.0, amount))"),
                    "callee_shift": ("    return round_cents(amount * rate)", "    return round_cents(amount * rate) + 15"),
                },
                {
                    "id": "lf_audit_ok",
                    "file": "audit.py",
                    "symbol": "summarize_entries",
                    "callee_file": None,
                    "callee_symbol": None,
                    "test_name": "test_audit",
                    "bug_old": "    return sum(e['cents'] for e in entries if e.get('ok'))",
                    "bug_new": "    return sum(e['cents'] for e in entries)",
                    "same_file_ortho": ("make_entry", "    return {'tx_id': tx_id, 'cents': cents, 'ok': cents >= 0}", "    return {'tx_id': tx_id, 'cents': cents, 'ok': cents >= 0, 'v': 1}"),
                    "same_symbol_edit": ("    return sum(e['cents'] for e in entries if e.get('ok'))", "    return sum(int(e['cents']) for e in entries if e.get('ok', False))"),
                    "callee_shift": None,
                },
                {
                    "id": "lf_exp_fmt",
                    "file": "exporter.py",
                    "symbol": "export_csv_row",
                    "callee_file": "rounding.py",
                    "callee_symbol": "format_cents",
                    "test_name": "test_exporter",
                    "bug_old": "    return f'{tx_id},{format_cents(cents)}'",
                    "bug_new": "    return f'{tx_id};{format_cents(cents)}'",
                    "same_file_ortho": ("csv_header", "    return 'tx_id,amount'", "    return 'tx_id,amount_usd'"),
                    "same_symbol_edit": ("    return f'{tx_id},{format_cents(cents)}'", "    return f'{tx_id.strip()},{format_cents(cents)}'"),
                    "callee_shift": ("    return f'{cents / 100:.2f}'", "    return f'${cents / 100:.2f}'"),
                },
            ],
        },
        "routemesh": {
            "role": "primary",
            "domain": "api_gateway",
            "files": {
                "__init__.py": "",
                "headers.py": (
                    "def normalize_header(name: str) -> str:\n"
                    "    return name.strip().lower()\n\n"
                    "def is_hop_header(name: str) -> bool:\n"
                    "    return normalize_header(name) in {'connection', 'keep-alive'}\n"
                ),
                "auth.py": (
                    "from headers import normalize_header\n\n"
                    "def extract_bearer(hdrs: dict) -> str:\n"
                    "    for k, v in hdrs.items():\n"
                    "        if normalize_header(k) == 'authorization' and v.startswith('Bearer '):\n"
                    "            return v[7:]\n"
                    "    return ''\n\n"
                    "def is_admin_scope(scopes: list) -> bool:\n"
                    "    return 'admin' in scopes\n"
                ),
                "ratelimit.py": (
                    "def allow_request(tokens: int, cost: int = 1) -> tuple:\n"
                    "    if tokens >= cost:\n"
                    "        return True, tokens - cost\n"
                    "    return False, tokens\n\n"
                    "def refill_tokens(current: int, added: int, cap: int) -> int:\n"
                    "    return min(cap, current + added)\n"
                ),
                "breaker.py": (
                    "def should_trip(failures: int, threshold: int = 5) -> bool:\n"
                    "    return failures >= threshold\n\n"
                    "def cooldown_ms(attempt: int) -> int:\n"
                    "    return min(30000, 1000 * (2 ** attempt))\n"
                ),
                "router.py": (
                    "from headers import normalize_header\n\n"
                    "def match_route(path: str, table: dict) -> str:\n"
                    "    for prefix, target in table.items():\n"
                    "        if path.startswith(prefix):\n"
                    "            return target\n"
                    "    return '404'\n\n"
                    "def canonical_host(host: str) -> str:\n"
                    "    return normalize_header(host).split(':')[0]\n"
                ),
                "retry.py": (
                    "from breaker import should_trip\n\n"
                    "def can_retry(status: int, failures: int, threshold: int = 5) -> bool:\n"
                    "    if should_trip(failures, threshold):\n"
                    "        return False\n"
                    "    return status in {502, 503, 504}\n\n"
                    "def max_attempts(idempotent: bool) -> int:\n"
                    "    return 3 if idempotent else 1\n"
                ),
                "metrics.py": (
                    "def error_ratio(errors: int, total: int) -> float:\n"
                    "    if total <= 0:\n"
                    "        return 0.0\n"
                    "    return round(errors / total, 4)\n\n"
                    "def p99_budget_ok(p99_ms: float, slo_ms: float) -> bool:\n"
                    "    return p99_ms <= slo_ms\n"
                ),
                "config.py": (
                    "GATEWAY_PORT = 8080\n"
                    "IDLE_TIMEOUT_S = 60\n"
                ),
                "test_suite.py": (
                    "import unittest\n"
                    "from auth import extract_bearer, is_admin_scope\n"
                    "from ratelimit import allow_request, refill_tokens\n"
                    "from breaker import should_trip, cooldown_ms\n"
                    "from router import match_route, canonical_host\n"
                    "from retry import can_retry, max_attempts\n"
                    "from metrics import error_ratio, p99_budget_ok\n\n"
                    "class TestRouteMesh(unittest.TestCase):\n"
                    "    def test_auth(self):\n"
                    "        self.assertEqual(extract_bearer({'Authorization': 'Bearer tok123'}), 'tok123')\n"
                    "    def test_ratelimit(self):\n"
                    "        self.assertEqual(allow_request(1, 1), (True, 0))\n"
                    "        self.assertEqual(allow_request(0, 1), (False, 0))\n"
                    "    def test_breaker(self):\n"
                    "        self.assertTrue(should_trip(5, 5))\n"
                    "        self.assertFalse(should_trip(4, 5))\n"
                    "    def test_router(self):\n"
                    "        self.assertEqual(match_route('/v1/orders', {'/v1': 'orders_svc'}), 'orders_svc')\n"
                    "        self.assertEqual(match_route('/unknown', {'/v1': 'orders_svc'}), '404')\n"
                    "    def test_retry(self):\n"
                    "        self.assertTrue(can_retry(503, 2, 5))\n"
                    "        self.assertFalse(can_retry(503, 5, 5))\n"
                    "    def test_metrics(self):\n"
                    "        self.assertEqual(error_ratio(1, 4), 0.25)\n"
                    "        self.assertEqual(error_ratio(0, 0), 0.0)\n\n"
                    "if __name__ == '__main__':\n"
                    "    unittest.main()\n"
                ),
            },
            "defects": [
                {
                    "id": "rm_auth_slice",
                    "file": "auth.py",
                    "symbol": "extract_bearer",
                    "callee_file": "headers.py",
                    "callee_symbol": "normalize_header",
                    "test_name": "test_auth",
                    "bug_old": "            return v[7:]",
                    "bug_new": "            return v[6:]",
                    "same_file_ortho": ("is_admin_scope", "    return 'admin' in scopes", "    return 'admin' in scopes or 'root' in scopes"),
                    "same_symbol_edit": ("        if normalize_header(k) == 'authorization' and v.startswith('Bearer '):", "        if normalize_header(k) == 'authorization' and v.startswith('Bearer ') and len(v) > 7:"),
                    "callee_shift": ("    return name.strip().lower()", "    return name.strip().upper()"),
                },
                {
                    "id": "rm_rl_bound",
                    "file": "ratelimit.py",
                    "symbol": "allow_request",
                    "callee_file": None,
                    "callee_symbol": None,
                    "test_name": "test_ratelimit",
                    "bug_old": "    if tokens >= cost:",
                    "bug_new": "    if tokens > cost:",
                    "same_file_ortho": ("refill_tokens", "    return min(cap, current + added)", "    return min(cap, max(0, current + added))"),
                    "same_symbol_edit": ("    if tokens >= cost:", "    if cost > 0 and tokens >= cost:"),
                    "callee_shift": None,
                },
                {
                    "id": "rm_brk_thresh",
                    "file": "breaker.py",
                    "symbol": "should_trip",
                    "callee_file": None,
                    "callee_symbol": None,
                    "test_name": "test_breaker",
                    "bug_old": "    return failures >= threshold",
                    "bug_new": "    return failures > threshold",
                    "same_file_ortho": ("cooldown_ms", "    return min(30000, 1000 * (2 ** attempt))", "    return min(60000, 1000 * (2 ** attempt))"),
                    "same_symbol_edit": ("    return failures >= threshold", "    return threshold > 0 and failures >= threshold"),
                    "callee_shift": None,
                },
                {
                    "id": "rm_rtr_404",
                    "file": "router.py",
                    "symbol": "match_route",
                    "callee_file": None,
                    "callee_symbol": None,
                    "test_name": "test_router",
                    "bug_old": "    return '404'",
                    "bug_new": "    return '500'",
                    "same_file_ortho": ("canonical_host", "    return normalize_header(host).split(':')[0]", "    return normalize_header(host).split(':')[0].rstrip('.')"),
                    "same_symbol_edit": ("    return '404'", "    return '404'  # fallback"),
                    "callee_shift": None,
                },
                {
                    "id": "rm_ret_503",
                    "file": "retry.py",
                    "symbol": "can_retry",
                    "callee_file": "breaker.py",
                    "callee_symbol": "should_trip",
                    "test_name": "test_retry",
                    "bug_old": "    return status in {502, 503, 504}",
                    "bug_new": "    return status in {502, 504}",
                    "same_file_ortho": ("max_attempts", "    return 3 if idempotent else 1", "    return 4 if idempotent else 1"),
                    "same_symbol_edit": ("    if should_trip(failures, threshold):", "    if failures < 0 or should_trip(failures, threshold):"),
                    "callee_shift": ("    return failures >= threshold", "    return failures >= max(1, threshold - 3)"),
                },
                {
                    "id": "rm_met_zero",
                    "file": "metrics.py",
                    "symbol": "error_ratio",
                    "callee_file": None,
                    "callee_symbol": None,
                    "test_name": "test_metrics",
                    "bug_old": "    if total <= 0:\n        return 0.0",
                    "bug_new": "    if total < 0:\n        return 0.0",
                    "same_file_ortho": ("p99_budget_ok", "    return p99_ms <= slo_ms", "    return p99_ms >= 0 and p99_ms <= slo_ms"),
                    "same_symbol_edit": ("    return round(errors / total, 4)", "    return round(max(0, errors) / total, 4)"),
                    "callee_shift": None,
                },
            ],
        },
        "schedcore": {
            "role": "transport",
            "domain": "dag_job_scheduler",
            "files": {
                "__init__.py": "",
                "quota.py": (
                    "def fits_quota(used: int, req: int, limit: int) -> bool:\n"
                    "    return used + req <= limit\n\n"
                    "def headroom(used: int, limit: int) -> int:\n"
                    "    return max(0, limit - used)\n"
                ),
                "dag.py": (
                    "def ready_tasks(deps: dict, done: set) -> list:\n"
                    "    return sorted(t for t, ds in deps.items() if t not in done and set(ds).issubset(done))\n\n"
                    "def leaf_tasks(deps: dict) -> list:\n"
                    "    return sorted(t for t, ds in deps.items() if not ds)\n"
                ),
                "priority.py": (
                    "def effective_priority(base: int, wait_s: int) -> int:\n"
                    "    return base + (wait_s // 60)\n\n"
                    "def is_urgent(score: int) -> bool:\n"
                    "    return score >= 10\n"
                ),
                "lease.py": (
                    "def lease_expired(now_s: int, issued_s: int, ttl_s: int = 30) -> bool:\n"
                    "    return (now_s - issued_s) >= ttl_s\n\n"
                    "def renew_deadline(now_s: int, ttl_s: int = 30) -> int:\n"
                    "    return now_s + ttl_s\n"
                ),
                "dispatch.py": (
                    "from quota import fits_quota\n"
                    "from priority import effective_priority\n\n"
                    "def select_batch(jobs: list, used: int, limit: int) -> list:\n"
                    "    ranked = sorted(jobs, key=lambda j: -effective_priority(j['prio'], j['wait']))\n"
                    "    chosen, cur = [], used\n"
                    "    for j in ranked:\n"
                    "        if fits_quota(cur, j['cpu'], limit):\n"
                    "            chosen.append(j['id'])\n"
                    "            cur += j['cpu']\n"
                    "    return chosen\n\n"
                    "def count_pending(jobs: list) -> int:\n"
                    "    return len(jobs)\n"
                ),
                "backoff.py": (
                    "from lease import lease_expired\n\n"
                    "def next_delay_s(retries: int, base_s: int = 2) -> int:\n"
                    "    return min(60, base_s * (2 ** retries))\n\n"
                    "def should_requeue(now_s: int, issued_s: int, ttl_s: int = 30) -> bool:\n"
                    "    return lease_expired(now_s, issued_s, ttl_s)\n"
                ),
                "config.py": (
                    "HEARTBEAT_S = 10\n"
                    "MAX_WORKERS = 32\n"
                ),
                "test_suite.py": (
                    "import unittest\n"
                    "from quota import fits_quota\n"
                    "from dag import ready_tasks\n"
                    "from priority import effective_priority\n"
                    "from lease import lease_expired\n"
                    "from dispatch import select_batch\n"
                    "from backoff import next_delay_s, should_requeue\n\n"
                    "class TestSchedCore(unittest.TestCase):\n"
                    "    def test_quota(self):\n"
                    "        self.assertTrue(fits_quota(4, 4, 8))\n"
                    "        self.assertFalse(fits_quota(5, 4, 8))\n"
                    "    def test_dag(self):\n"
                    "        self.assertEqual(ready_tasks({'a': [], 'b': ['a']}, {'a'}), ['b'])\n"
                    "    def test_priority(self):\n"
                    "        self.assertEqual(effective_priority(5, 120), 7)\n"
                    "    def test_lease(self):\n"
                    "        self.assertTrue(lease_expired(130, 100, 30))\n"
                    "        self.assertFalse(lease_expired(129, 100, 30))\n"
                    "    def test_dispatch(self):\n"
                    "        jobs = [{'id': 'j1', 'prio': 1, 'wait': 0, 'cpu': 4}, {'id': 'j2', 'prio': 5, 'wait': 0, 'cpu': 4}]\n"
                    "        self.assertEqual(select_batch(jobs, 0, 4), ['j2'])\n"
                    "    def test_backoff(self):\n"
                    "        self.assertEqual(next_delay_s(3, 2), 16)\n"
                    "        self.assertTrue(should_requeue(130, 100, 30))\n\n"
                    "if __name__ == '__main__':\n"
                    "    unittest.main()\n"
                ),
            },
            "defects": [
                {
                    "id": "sc_quota_eq",
                    "file": "quota.py",
                    "symbol": "fits_quota",
                    "callee_file": None,
                    "callee_symbol": None,
                    "test_name": "test_quota",
                    "bug_old": "    return used + req <= limit",
                    "bug_new": "    return used + req < limit",
                    "same_file_ortho": ("headroom", "    return max(0, limit - used)", "    return max(0, int(limit - used))"),
                    "same_symbol_edit": ("    return used + req <= limit", "    return req >= 0 and used + req <= limit"),
                    "callee_shift": None,
                },
                {
                    "id": "sc_dag_sub",
                    "file": "dag.py",
                    "symbol": "ready_tasks",
                    "callee_file": None,
                    "callee_symbol": None,
                    "test_name": "test_dag",
                    "bug_old": "    return sorted(t for t, ds in deps.items() if t not in done and set(ds).issubset(done))",
                    "bug_new": "    return sorted(t for t, ds in deps.items() if set(ds).issubset(done))",
                    "same_file_ortho": ("leaf_tasks", "    return sorted(t for t, ds in deps.items() if not ds)", "    return sorted(t for t, ds in deps.items() if len(ds) == 0)"),
                    "same_symbol_edit": ("    return sorted(t for t, ds in deps.items() if t not in done and set(ds).issubset(done))", "    return sorted(t for t, ds in deps.items() if (t not in done) and all(d in done for d in ds))"),
                    "callee_shift": None,
                },
                {
                    "id": "sc_prio_div",
                    "file": "priority.py",
                    "symbol": "effective_priority",
                    "callee_file": None,
                    "callee_symbol": None,
                    "test_name": "test_priority",
                    "bug_old": "    return base + (wait_s // 60)",
                    "bug_new": "    return base + (wait_s // 30)",
                    "same_file_ortho": ("is_urgent", "    return score >= 10", "    return score >= 12"),
                    "same_symbol_edit": ("    return base + (wait_s // 60)", "    return base + max(0, wait_s // 60)"),
                    "callee_shift": None,
                },
                {
                    "id": "sc_lease_eq",
                    "file": "lease.py",
                    "symbol": "lease_expired",
                    "callee_file": None,
                    "callee_symbol": None,
                    "test_name": "test_lease",
                    "bug_old": "    return (now_s - issued_s) >= ttl_s",
                    "bug_new": "    return (now_s - issued_s) > ttl_s",
                    "same_file_ortho": ("renew_deadline", "    return now_s + ttl_s", "    return max(now_s, now_s + ttl_s)"),
                    "same_symbol_edit": ("    return (now_s - issued_s) >= ttl_s", "    return ttl_s <= 0 or (now_s - issued_s) >= ttl_s"),
                    "callee_shift": None,
                },
                {
                    "id": "sc_disp_sort",
                    "file": "dispatch.py",
                    "symbol": "select_batch",
                    "callee_file": "quota.py",
                    "callee_symbol": "fits_quota",
                    "test_name": "test_dispatch",
                    "bug_old": "    ranked = sorted(jobs, key=lambda j: -effective_priority(j['prio'], j['wait']))",
                    "bug_new": "    ranked = sorted(jobs, key=lambda j: effective_priority(j['prio'], j['wait']))",
                    "same_file_ortho": ("count_pending", "    return len(jobs)", "    return sum(1 for _ in jobs)"),
                    "same_symbol_edit": ("        if fits_quota(cur, j['cpu'], limit):", "        if j['cpu'] > 0 and fits_quota(cur, j['cpu'], limit):"),
                    "callee_shift": ("    return used + req <= limit", "    return used + req < limit"),
                },
                {
                    "id": "sc_requeue_ttl",
                    "file": "backoff.py",
                    "symbol": "should_requeue",
                    "callee_file": "lease.py",
                    "callee_symbol": "lease_expired",
                    "test_name": "test_backoff",
                    "bug_old": "    return lease_expired(now_s, issued_s, ttl_s)",
                    "bug_new": "    return not lease_expired(now_s, issued_s, ttl_s)",
                    "same_file_ortho": ("next_delay_s", "    return min(60, base_s * (2 ** retries))", "    return min(60, max(1, base_s * (2 ** retries)))"),
                    "same_symbol_edit": ("    return lease_expired(now_s, issued_s, ttl_s)", "    return ttl_s > 0 and lease_expired(now_s, issued_s, ttl_s)"),
                    "callee_shift": ("    return (now_s - issued_s) >= ttl_s", "    return (now_s - issued_s) >= (ttl_s + 10)"),
                },
            ],
        },
        "queryvault": {
            "role": "transport",
            "domain": "query_engine_cache",
            "files": {
                "__init__.py": "",
                "codec.py": (
                    "def encode_key(ns: str, key: str) -> str:\n"
                    "    return f'{ns}:{key}'\n\n"
                    "def decode_key(raw: str) -> tuple:\n"
                    "    ns, key = raw.split(':', 1)\n"
                    "    return ns, key\n"
                ),
                "cache.py": (
                    "from codec import encode_key\n\n"
                    "def cache_get(store: dict, ns: str, key: str, default=None):\n"
                    "    return store.get(encode_key(ns, key), default)\n\n"
                    "def cache_size(store: dict) -> int:\n"
                    "    return len(store)\n"
                ),
                "eviction.py": (
                    "def select_victims(keys: list, cap: int) -> list:\n"
                    "    if len(keys) <= cap:\n"
                    "        return []\n"
                    "    return keys[:len(keys) - cap]\n\n"
                    "def needs_eviction(count: int, cap: int) -> bool:\n"
                    "    return count > cap\n"
                ),
                "filter_ops.py": (
                    "def filter_rows(rows: list, col: str, min_val: int) -> list:\n"
                    "    return [r for r in rows if r.get(col, 0) >= min_val]\n\n"
                    "def project_cols(rows: list, cols: list) -> list:\n"
                    "    return [{c: r.get(c) for c in cols} for r in rows]\n"
                ),
                "agg.py": (
                    "from filter_ops import filter_rows\n\n"
                    "def mean_col(rows: list, col: str) -> float:\n"
                    "    vals = [r[col] for r in rows if col in r]\n"
                    "    if not vals:\n"
                    "        return 0.0\n"
                    "    return round(sum(vals) / len(vals), 3)\n\n"
                    "def filtered_count(rows: list, col: str, min_val: int) -> int:\n"
                    "    return len(filter_rows(rows, col, min_val))\n"
                ),
                "planner.py": (
                    "def choose_scan(rows: int, selectivity: float) -> str:\n"
                    "    if rows >= 1000 and selectivity <= 0.15:\n"
                    "        return 'index_scan'\n"
                    "    return 'seq_scan'\n\n"
                    "def estimate_cost(rows: int, factor: float = 1.0) -> float:\n"
                    "    return round(rows * factor, 2)\n"
                ),
                "config.py": (
                    "PAGE_SIZE = 4096\n"
                    "DEFAULT_CAP = 128\n"
                ),
                "test_suite.py": (
                    "import unittest\n"
                    "from cache import cache_get\n"
                    "from eviction import select_victims\n"
                    "from filter_ops import filter_rows\n"
                    "from agg import mean_col, filtered_count\n"
                    "from planner import choose_scan\n"
                    "from codec import encode_key\n\n"
                    "class TestQueryVault(unittest.TestCase):\n"
                    "    def test_cache(self):\n"
                    "        self.assertEqual(cache_get({'u:1': 'ok'}, 'u', '1'), 'ok')\n"
                    "    def test_eviction(self):\n"
                    "        self.assertEqual(select_victims(['a', 'b', 'c'], 2), ['a'])\n"
                    "        self.assertEqual(select_victims(['a', 'b'], 2), [])\n"
                    "    def test_filter(self):\n"
                    "        self.assertEqual(len(filter_rows([{'x': 5}, {'x': 10}], 'x', 5)), 2)\n"
                    "    def test_agg(self):\n"
                    "        self.assertEqual(mean_col([{'v': 2}, {'v': 4}], 'v'), 3.0)\n"
                    "        self.assertEqual(filtered_count([{'v': 2}, {'v': 4}], 'v', 2), 2)\n"
                    "    def test_planner(self):\n"
                    "        self.assertEqual(choose_scan(1000, 0.15), 'index_scan')\n"
                    "        self.assertEqual(choose_scan(500, 0.05), 'seq_scan')\n"
                    "    def test_codec(self):\n"
                    "        self.assertEqual(encode_key('ns', 'k1'), 'ns:k1')\n\n"
                    "if __name__ == '__main__':\n"
                    "    unittest.main()\n"
                ),
            },
            "defects": [
                {
                    "id": "qv_cache_def",
                    "file": "cache.py",
                    "symbol": "cache_get",
                    "callee_file": "codec.py",
                    "callee_symbol": "encode_key",
                    "test_name": "test_cache",
                    "bug_old": "    return store.get(encode_key(ns, key), default)",
                    "bug_new": "    return store.get(key, default)",
                    "same_file_ortho": ("cache_size", "    return len(store)", "    return len(store.keys())"),
                    "same_symbol_edit": ("    return store.get(encode_key(ns, key), default)", "    k = encode_key(ns, key)\n    return store.get(k, default)"),
                    "callee_shift": ("    return f'{ns}:{key}'", "    return f'{ns}/{key}'"),
                },
                {
                    "id": "qv_evict_cnt",
                    "file": "eviction.py",
                    "symbol": "select_victims",
                    "callee_file": None,
                    "callee_symbol": None,
                    "test_name": "test_eviction",
                    "bug_old": "    return keys[:len(keys) - cap]",
                    "bug_new": "    return keys[:len(keys) - cap + 1]",
                    "same_file_ortho": ("needs_eviction", "    return count > cap", "    return cap >= 0 and count > cap"),
                    "same_symbol_edit": ("    if len(keys) <= cap:", "    if cap < 0 or len(keys) <= cap:"),
                    "callee_shift": None,
                },
                {
                    "id": "qv_filt_eq",
                    "file": "filter_ops.py",
                    "symbol": "filter_rows",
                    "callee_file": None,
                    "callee_symbol": None,
                    "test_name": "test_filter",
                    "bug_old": "    return [r for r in rows if r.get(col, 0) >= min_val]",
                    "bug_new": "    return [r for r in rows if r.get(col, 0) > min_val]",
                    "same_file_ortho": ("project_cols", "    return [{c: r.get(c) for c in cols} for r in rows]", "    return [{c: r.get(c, None) for c in cols} for r in rows]"),
                    "same_symbol_edit": ("    return [r for r in rows if r.get(col, 0) >= min_val]", "    return [r for r in rows if col in r and r[col] >= min_val]"),
                    "callee_shift": None,
                },
                {
                    "id": "qv_agg_filt",
                    "file": "agg.py",
                    "symbol": "filtered_count",
                    "callee_file": "filter_ops.py",
                    "callee_symbol": "filter_rows",
                    "test_name": "test_agg",
                    "bug_old": "    return len(filter_rows(rows, col, min_val))",
                    "bug_new": "    return len(filter_rows(rows, col, min_val)) - 1",
                    "same_file_ortho": ("mean_col", "    return round(sum(vals) / len(vals), 3)", "    return round(float(sum(vals)) / len(vals), 3)"),
                    "same_symbol_edit": ("    return len(filter_rows(rows, col, min_val))", "    return max(0, len(filter_rows(rows, col, min_val)))"),
                    "callee_shift": ("    return [r for r in rows if r.get(col, 0) >= min_val]", "    return [r for r in rows if r.get(col, 0) > min_val]"),
                },
                {
                    "id": "qv_plan_eq",
                    "file": "planner.py",
                    "symbol": "choose_scan",
                    "callee_file": None,
                    "callee_symbol": None,
                    "test_name": "test_planner",
                    "bug_old": "    if rows >= 1000 and selectivity <= 0.15:",
                    "bug_new": "    if rows > 1000 and selectivity < 0.15:",
                    "same_file_ortho": ("estimate_cost", "    return round(rows * factor, 2)", "    return round(max(0, rows) * factor, 2)"),
                    "same_symbol_edit": ("    if rows >= 1000 and selectivity <= 0.15:", "    if rows >= 1000 and 0.0 <= selectivity <= 0.15:"),
                    "callee_shift": None,
                },
                {
                    "id": "qv_codec_sep",
                    "file": "codec.py",
                    "symbol": "encode_key",
                    "callee_file": None,
                    "callee_symbol": None,
                    "test_name": "test_codec",
                    "bug_old": "    return f'{ns}:{key}'",
                    "bug_new": "    return f'{ns}-{key}'",
                    "same_file_ortho": ("decode_key", "    ns, key = raw.split(':', 1)", "    ns, key = raw.split(':', maxsplit=1)"),
                    "same_symbol_edit": ("    return f'{ns}:{key}'", "    return f'{ns.strip()}:{key.strip()}'"),
                    "callee_shift": None,
                },
            ],
        },
    }


def synthesize_agent_patch(clean_src: str, defect: dict, patch_style: str) -> str:
    """Construct a deterministic control from the known-good source."""
    if patch_style == "minimal":
        return clean_src
    if patch_style == "defensive_guard":
        lines = clean_src.splitlines()
        out = []
        for ln in lines:
            out.append(ln)
            if f"def {defect['symbol']}(" in ln:
                out.append("    # agent-verified guard")
        return "\n".join(out) + "\n"
    if patch_style == "refactor_broad":
        lines = clean_src.splitlines()
        out = []
        for ln in lines:
            out.append(ln)
            if f"def {defect['symbol']}(" in ln:
                out.append(f'    """Validated fix for {defect["symbol"]}."""')
        return "\n".join(out) + "\n"
    raise ValueError(patch_style)


CHURN_PROFILES = {
    "low_churn": {
        "k_probs": {0: 0.35, 1: 0.35, 2: 0.20, 3: 0.10},
        "evo_probs_k1": {"R1_ORTHOGONAL": 0.42, "R2_SELF_HEAL": 0.19, "R3_SAME_FILE_ORTHO": 0.17, "R4_SAME_SYMBOL_CONFLICT": 0.09, "R5_TRANSITIVE_CALLEE_SHIFT": 0.07, "R6_COMMENT_HUNK_CONFLICT": 0.06},
        "evo_probs_k2": {"R1_ORTHOGONAL": 0.28, "R2_SELF_HEAL": 0.26, "R3_SAME_FILE_ORTHO": 0.17, "R4_SAME_SYMBOL_CONFLICT": 0.13, "R5_TRANSITIVE_CALLEE_SHIFT": 0.09, "R6_COMMENT_HUNK_CONFLICT": 0.07},
        "evo_probs_k3": {"R1_ORTHOGONAL": 0.18, "R2_SELF_HEAL": 0.33, "R3_SAME_FILE_ORTHO": 0.14, "R4_SAME_SYMBOL_CONFLICT": 0.17, "R5_TRANSITIVE_CALLEE_SHIFT": 0.11, "R6_COMMENT_HUNK_CONFLICT": 0.07},
    },
    "med_churn": {
        "k_probs": {0: 0.20, 1: 0.30, 2: 0.30, 3: 0.20},
        "evo_probs_k1": {"R1_ORTHOGONAL": 0.31, "R2_SELF_HEAL": 0.23, "R3_SAME_FILE_ORTHO": 0.17, "R4_SAME_SYMBOL_CONFLICT": 0.13, "R5_TRANSITIVE_CALLEE_SHIFT": 0.09, "R6_COMMENT_HUNK_CONFLICT": 0.07},
        "evo_probs_k2": {"R1_ORTHOGONAL": 0.18, "R2_SELF_HEAL": 0.32, "R3_SAME_FILE_ORTHO": 0.15, "R4_SAME_SYMBOL_CONFLICT": 0.16, "R5_TRANSITIVE_CALLEE_SHIFT": 0.11, "R6_COMMENT_HUNK_CONFLICT": 0.08},
        "evo_probs_k3": {"R1_ORTHOGONAL": 0.10, "R2_SELF_HEAL": 0.38, "R3_SAME_FILE_ORTHO": 0.11, "R4_SAME_SYMBOL_CONFLICT": 0.20, "R5_TRANSITIVE_CALLEE_SHIFT": 0.13, "R6_COMMENT_HUNK_CONFLICT": 0.08},
    },
    "high_churn": {
        "k_probs": {0: 0.10, 1: 0.20, 2: 0.35, 3: 0.35},
        "evo_probs_k1": {"R1_ORTHOGONAL": 0.22, "R2_SELF_HEAL": 0.28, "R3_SAME_FILE_ORTHO": 0.15, "R4_SAME_SYMBOL_CONFLICT": 0.16, "R5_TRANSITIVE_CALLEE_SHIFT": 0.11, "R6_COMMENT_HUNK_CONFLICT": 0.08},
        "evo_probs_k2": {"R1_ORTHOGONAL": 0.12, "R2_SELF_HEAL": 0.36, "R3_SAME_FILE_ORTHO": 0.11, "R4_SAME_SYMBOL_CONFLICT": 0.20, "R5_TRANSITIVE_CALLEE_SHIFT": 0.13, "R6_COMMENT_HUNK_CONFLICT": 0.08},
        "evo_probs_k3": {"R1_ORTHOGONAL": 0.07, "R2_SELF_HEAL": 0.41, "R3_SAME_FILE_ORTHO": 0.08, "R4_SAME_SYMBOL_CONFLICT": 0.22, "R5_TRANSITIVE_CALLEE_SHIFT": 0.14, "R6_COMMENT_HUNK_CONFLICT": 0.08},
    },
}


def sample_from_dict(rng: random.Random, probs: Dict) -> object:
    keys = list(probs.keys())
    return rng.choices(keys, weights=[probs[k] for k in keys], k=1)[0]


def build_boundary_repo(root: Path, mode: str):
    pkg = root / "pkg"
    tests = root / "tests"
    pkg.mkdir(parents=True, exist_ok=True)
    tests.mkdir(parents=True, exist_ok=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (tests / "__init__.py").write_text("", encoding="utf-8")

    (pkg / "codec.py").write_text(
        'def encode_token(user: str, role: str) -> str:\n'
        '    return f"{user}:{role}"\n',
        encoding="utf-8"
    )
    (pkg / "service.py").write_text(
        'from pkg.codec import encode_token\n\n'
        'def build_record(user: str, role: str) -> str:\n'
        '    return encode_token(user, role)\n\n'
        'def sibling_metric(x: int) -> int:\n'
        '    return x + 1\n',
        encoding="utf-8"
    )
    (pkg / "dispatch.py").write_text(
        'def handle_fast(payload: str) -> str:\n'
        '    return payload.strip().lower()\n\n'
        'HANDLERS = {"fast": handle_fast}\n',
        encoding="utf-8"
    )

    if mode in ("R7_TWO_HOP", "R1_ORTHO_2HOP", "R3_SIBLING_2HOP"):
        (pkg / "entry.py").write_text(
            'from pkg.service import build_record\n\n'
            'def format_session(user: str, role: str) -> str:\n'
            '    return f"BAD-{user}"\n\n'
            'def unrelated_helper(v: int) -> int:\n'
            '    return v * 2\n',
            encoding="utf-8"
        )
        (tests / "test_pipeline.py").write_text(
            'import unittest\n'
            'from pkg.codec import encode_token\n'
            'from pkg.entry import format_session\n\n'
            'class TestPipeline(unittest.TestCase):\n'
            '    def test_codec_direct(self):\n'
            '        self.assertEqual(encode_token("alice", "admin"), "alice:admin")\n\n'
            '    def test_format_session(self):\n'
            '        self.assertEqual(format_session("alice", "admin"), "OK|alice:admin")\n',
            encoding="utf-8"
        )
    else:
        (pkg / "entry.py").write_text(
            'from pkg.dispatch import HANDLERS\n\n'
            'def process_event(kind: str, payload: str) -> str:\n'
            '    return payload\n\n'
            'def unrelated_helper(v: int) -> int:\n'
            '    return v * 2\n',
            encoding="utf-8"
        )
        (tests / "test_pipeline.py").write_text(
            'import unittest\n'
            'from pkg.dispatch import handle_fast\n'
            'from pkg.entry import process_event\n\n'
            'class TestPipeline(unittest.TestCase):\n'
            '    def test_dispatch_direct(self):\n'
            '        self.assertEqual(handle_fast("  Hello  "), "hello")\n\n'
            '    def test_process_event(self):\n'
            '        self.assertEqual(process_event("fast", "  Hello  "), "EVT:hello")\n',
            encoding="utf-8"
        )


def inject_llm_patch_noise(clean_src: str, defect: dict, noise_kind: str) -> str:
    """Construct a deterministic control from the known-good source."""
    lines = clean_src.splitlines()
    if noise_kind == "clean_minimal":
        return clean_src
    elif noise_kind == "docstring_comment":
        out = []
        for ln in lines:
            out.append(ln)
            if f"def {defect['symbol']}(" in ln:
                out.append("    # Agent note: enforce contract invariant")
        return "\n".join(out) + "\n"
    elif noise_kind == "import_churn":
        return "from typing import Any  # LLM-added typing import\n" + clean_src
    elif noise_kind == "helper_and_format":
        return clean_src.rstrip() + "\n\ndef _agent_sanitize(val):\n    return val\n"
    elif noise_kind == "combined_noisy":
        out = ["from typing import Optional  # LLM-added typing import"]
        for ln in lines:
            out.append(ln)
            if f"def {defect['symbol']}(" in ln:
                out.append("    # Agent fix: normalize edge case safely")
        out.append("")
        out.append("def _agent_noop_guard(x):")
        out.append("    return x")
        return "\n".join(out) + "\n"
    raise ValueError(noise_kind)


