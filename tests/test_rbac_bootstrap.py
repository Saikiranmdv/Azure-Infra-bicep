"""Exercise the complete RBAC helper with a strict, stateful fake Azure CLI."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]

FAKE_AZ = r'''#!/usr/bin/env python3
import json, os, sys, uuid
from pathlib import Path
args = sys.argv[1:]
state_path = Path(os.environ['AZ_BOOTSTRAP_STATE'])
state = json.loads(state_path.read_text())
state['calls'].append(args)
def save():
    state_path.write_text(json.dumps(state))
def value(flag):
    return args[args.index(flag) + 1]
def finish(output=None):
    save()
    if output is not None:
        print(output)
    sys.exit(0)
if args[:2] == ['account', 'set']:
    finish()
if args[:2] == ['account', 'show']:
    finish(os.environ['TENANT_ID'])
if args[:3] == ['ad', 'sp', 'show']:
    finish('principal-' + value('--id'))
if args[:2] == ['group', 'exists']:
    finish('true' if value('--name') in state['groups'] else 'false')
if args[:2] == ['group', 'create']:
    state['groups'].append(value('--name'))
    finish()
if args[:3] == ['role', 'definition', 'list']:
    finish(state['roles'].get(value('--name'), ''))
if args[:3] in (['role', 'definition', 'create'], ['role', 'definition', 'update']):
    role = json.loads(Path(value('--role-definition').removeprefix('@')).read_text())
    name = role.get('RoleName', role['Name'])
    role_id = state['roles'].setdefault(name, str(uuid.uuid5(uuid.NAMESPACE_OID, name)))
    finish(role_id)
if args[:3] == ['role', 'assignment', 'list']:
    if '--scope' in args and '--all' in args:
        save()
        sys.exit('ERROR: group or scope are not required when --all is used')
    if os.environ.get('AZ_BOOTSTRAP_DENY_LOOKUP') == '1':
        save()
        sys.exit('ERROR: AuthorizationFailed')
    assert '--assignee-object-id' in args, 'Use the resolved principal ID without a Graph lookup'
    assert value('--fill-principal-name') == 'false'
    assert value('--fill-role-definition-name') == 'false'
    principal, scope = value('--assignee-object-id'), value('--scope')
    query = value('--query')
    for assignment in state['assignments']:
        if (assignment['principal'] == principal and assignment['scope'] == scope
                and assignment['role'] in query):
            finish(assignment['id'])
    finish('')
if args[:3] == ['role', 'assignment', 'create']:
    assert value('--assignee-principal-type') == 'ServicePrincipal'
    state['assignments'].append({
        'principal': value('--assignee-object-id'),
        'role': value('--role'),
        'scope': value('--scope'),
        'id': 'assignment-' + str(len(state['assignments']) + 1)
    })
    finish()
save()
sys.exit('Unexpected command in test fake: ' + ' '.join(args))
'''


@unittest.skipUnless(shutil.which('jq'), 'The RBAC helper requires jq')
class RbacBootstrapTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        shutil.copytree(ROOT / 'scripts', self.root / 'scripts')
        shutil.copytree(ROOT / 'infra/rbac', self.root / 'infra/rbac')
        for label in ('dev', 'prod'):
            path = self.root / f'.build/bicep/parameters/main.{label}.json'
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({'parameters': {'resourceGroups': {'value': [
                {'name': f'rg-security-automation-{label}-bicep', 'location': 'eastus'}
            ]}}}))
        (self.root / 'bin').mkdir()
        fake = self.root / 'bin/az'
        fake.write_text(FAKE_AZ)
        fake.chmod(0o755)
        self.state_path = self.root / 'azure-state.json'
        self.state_path.write_text(json.dumps({
            'calls': [], 'roles': {}, 'assignments': [],
            'groups': ['rg-security-automation-prod-bicep']
        }))
        self.env = {
            **os.environ,
            'PATH': str(self.root / 'bin') + os.pathsep + os.environ['PATH'],
            'AZ_BOOTSTRAP_STATE': str(self.state_path),
            'SUBSCRIPTION_ID': 'test-subscription', 'TENANT_ID': 'test-tenant',
            'PREVIEW_CLIENT_ID': 'preview', 'DEVELOPMENT_CLIENT_ID': 'dev',
            'PRODUCTION_CLIENT_ID': 'prod'
        }

    def run_bootstrap(self):
        return subprocess.run(['bash', str(self.root / 'scripts/bootstrap-environment-rbac.sh')],
                              cwd=self.root, env=self.env, capture_output=True, text=True)

    def test_scoped_lookup_and_rerun_do_not_duplicate_assignments(self):
        for _ in range(2):
            result = self.run_bootstrap()
            self.assertEqual(result.returncode, 0, result.stderr)
        state = json.loads(self.state_path.read_text())
        self.assertEqual(len(state['roles']), 3)
        self.assertEqual(len(state['assignments']), 5)
        self.assertEqual(len([call for call in state['calls'] if call[:3] == ['role', 'assignment', 'create']]), 5)
        self.assertEqual(state['groups'].count('rg-security-automation-dev-bicep'), 1)
        for principal, group in [('principal-dev', 'dev'), ('principal-prod', 'prod')]:
            scoped = [item for item in state['assignments'] if item['principal'] == principal and '/resourceGroups/' in item['scope']]
            self.assertEqual(len(scoped), 1)
            self.assertEqual(scoped[0]['scope'], f'/subscriptions/test-subscription/resourceGroups/rg-security-automation-{group}-bicep')

    def test_denied_lookup_stops_instead_of_treating_failure_as_missing_assignment(self):
        self.env['AZ_BOOTSTRAP_DENY_LOOKUP'] = '1'
        result = self.run_bootstrap()
        self.assertNotEqual(result.returncode, 0)
        state = json.loads(self.state_path.read_text())
        self.assertEqual(state['assignments'], [])
        self.assertFalse(any(call[:3] == ['role', 'assignment', 'create'] for call in state['calls']))


if __name__ == '__main__':
    unittest.main()
