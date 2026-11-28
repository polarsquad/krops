#!/usr/bin/env python3
"""Exercise the aws-e2e-virtualized failure diagnostics through fake docker/kind/kubectl."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts' / 'aws-e2e-virtualized.sh'
CLUSTER = 'krops-diagnostics-test-cluster'
PULL_ERROR = 'Failed to pull image "registry.k8s.io/cluster-api-aws/cluster-api-aws-controller:v2.13.1": dial tcp: i/o timeout'

PREAMBLE = '''#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
with open(os.environ['LOG'], 'a') as f:
    f.write(json.dumps([os.path.basename(sys.argv[0]), *args]) + '\\n')
'''

FAKES = {
    'docker': 'sys.exit(0)\n',
    'kind': '''if 'create' in args:
    sys.exit(7)
''',
    'kubectl': f'''if os.environ.get('FAIL_KUBECTL') == '1':
    print('The connection to the server localhost:8080 was refused', file=sys.stderr)
    sys.exit(1)
if 'events' in args:
    print('NAMESPACE  LAST SEEN  TYPE     REASON  OBJECT  MESSAGE')
    print('capa-system  2m  Warning  Failed  pod/capa-controller-manager-0  {PULL_ERROR}')
elif 'get' in args and 'pods' in args and any('jsonpath' in a for a in args):
    print('pod-0')
elif 'logs' in args and os.environ.get('FAIL_LOGS') == '1':
    print('Error from server: container is waiting to start', file=sys.stderr)
    sys.exit(1)
''',
}


class AwsE2eVirtualizedDiagnostics(unittest.TestCase):
    def run_script(self, env=None):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            log = path / 'log'
            for name, body in FAKES.items():
                (path / name).write_text(PREAMBLE + body)
                (path / name).chmod(0o755)
            proc_env = {k: v for k, v in os.environ.items()
                        if not k.startswith(('KROPS_', 'BASH_FUNC_')) and k not in ('BASH_ENV', 'ENV')}
            proc_env.update(PATH=f'{tmp}:{os.environ["PATH"]}', TMPDIR=tmp, HOME=tmp, LOG=str(log),
                            KUBECONFIG=str(path / 'no-kubeconfig'),
                            DOCKER_HOST=f'unix://{path}/no-docker.sock',
                            KROPS_E2E_KIND_CLUSTER=CLUSTER, FAIL_KUBECTL='0', FAIL_LOGS='0')
            proc_env.update(env or {})
            for name in FAKES:
                self.assertEqual(shutil.which(name, path=proc_env['PATH']), str(path / name))
            result = subprocess.run(['bash', str(SCRIPT)], cwd=ROOT, env=proc_env,
                                    capture_output=True, text=True, timeout=60, check=False)
            calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
            return result, calls

    def test_failure_dump_prints_warning_events(self):
        result, calls = self.run_script()
        self.assertEqual(result.returncode, 7, result.stderr)
        self.assertIn(PULL_ERROR, result.stdout)
        events = [i for i, c in enumerate(calls)
                  if c[0] == 'kubectl' and 'events' in c
                  and ('-A' in c or '--all-namespaces' in c)
                  and '--types=Warning' in c
                  and any(a.startswith('--request-timeout') for a in c)]
        self.assertTrue(events, calls)
        delete = [i for i, c in enumerate(calls) if c == ['kind', 'delete', 'cluster', '--name', CLUSTER]]
        self.assertTrue(delete, calls)
        self.assertGreater(delete[0], events[0], calls)

    def test_failing_diagnostics_keep_status_and_teardown(self):
        result, calls = self.run_script({'FAIL_KUBECTL': '1'})
        self.assertEqual(result.returncode, 7, result.stderr)
        self.assertIn(['kind', 'delete', 'cluster', '--name', CLUSTER], calls)

    def test_failing_logs_keep_status_and_teardown(self):
        result, calls = self.run_script({'FAIL_LOGS': '1'})
        self.assertEqual(result.returncode, 7, result.stderr)
        self.assertIn(['kind', 'delete', 'cluster', '--name', CLUSTER], calls)
        kubectl = [c for c in calls if c[0] == 'kubectl']
        self.assertTrue(any('logs' in c for c in kubectl), calls)

    def test_diagnostics_never_read_secrets(self):
        result, calls = self.run_script()
        self.assertEqual(result.returncode, 7, result.stderr)
        kubectl = [c for c in calls if c[0] == 'kubectl']
        self.assertTrue(any('get' in c and 'pods' in c for c in kubectl), calls)
        self.assertTrue(any('logs' in c for c in kubectl), calls)
        for call in kubectl:
            for arg in call[1:]:
                tokens = re.split(r'[^a-z]+', arg.lower())
                self.assertFalse({'secret', 'secrets', 'describe'} & set(tokens), call)


if __name__ == '__main__':
    unittest.main()
