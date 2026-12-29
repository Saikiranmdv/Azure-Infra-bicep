"""Exercise the complete RBAC helper with a strict, stateful fake Azure CLI."""
import json
from fnmatch import fnmatchcase
import os
from pathlib import Path
import shutil
import re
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
        print(json.dumps(output) if isinstance(output, (dict, list)) else output)
    sys.exit(0)
if args[:2] == ['account', 'set']:
    finish()
if args[:2] == ['account', 'show']:
    finish(os.environ['TENANT_ID'])
if args[:3] == ['ad', 'sp', 'show']:
    finish('principal-' + value('--id'))
if args[:3] == ['provider', 'operation', 'show']:
    finish(json.loads(Path(os.environ['AZ_BOOTSTRAP_OPERATIONS']).read_text()))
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
    state.setdefault('definitions', {})[role_id] = role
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
        for label in ('dev', 'test', 'prod'):
            path = self.root / f'.build/bicep/parameters/main.{label}.json'
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({'parameters': {'environment': {'value': label}, 'resourceGroups': {'value': [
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
            'AZ_BOOTSTRAP_OPERATIONS': str(ROOT / 'tests/fixtures/automation-operations.json'),
            'SUBSCRIPTION_ID': 'test-subscription', 'TENANT_ID': 'test-tenant',
            'PREVIEW_CLIENT_ID': 'preview', 'DEVELOPMENT_CLIENT_ID': 'dev',
            'TEST_CLIENT_ID': 'test',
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
        self.assertEqual(len(state['assignments']), 7)
        self.assertEqual(len([call for call in state['calls'] if call[:3] == ['role', 'assignment', 'create']]), 7)
        self.assertEqual(state['groups'].count('rg-security-automation-dev-bicep'), 1)
        self.assertEqual(state['groups'].count('rg-security-automation-test-bicep'), 1)
        for principal, group in [('principal-dev', 'dev'), ('principal-test', 'test'), ('principal-prod', 'prod')]:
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

    def permissions(self):
        result = self.run_bootstrap()
        self.assertEqual(result.returncode, 0, result.stderr)
        state = json.loads(self.state_path.read_text())

        def allowed(principal, action, scope):
            for assignment in state['assignments']:
                parent = assignment['scope'].lower()
                if assignment['principal'] != principal or not (scope.lower() == parent or scope.lower().startswith(parent + '/')):
                    continue
                role = state['definitions'][assignment['role']]
                matches = lambda pattern: fnmatchcase(action.lower(), pattern.lower())
                if any(map(matches, role['Actions'])) and not any(map(matches, role['NotActions'])):
                    return True
            return False

        return allowed

    def managed_automation_types(self):
        # Derive types from the actual modules so adding a child resource cannot
        # silently leave the preview/writer roles behind again.
        resource_types = set()
        for module in (ROOT / 'infra/bicep/modules').rglob('*.bicep'):
            resource_types.update(re.findall(r"resource\s+\w+\s+'(Microsoft\.Automation/[^'@]+)@", module.read_text()))
        self.assertTrue(resource_types)
        return resource_types

    def test_preview_can_read_managed_automation_types_but_cannot_write_or_run_jobs(self):
        allowed = self.permissions()
        scope = '/subscriptions/test-subscription/resourceGroups/rg-security-automation-dev-bicep/providers/Microsoft.Automation/automationAccounts/account/runtimeEnvironments/runtime'
        for resource_type in self.managed_automation_types():
            self.assertTrue(allowed('principal-preview', resource_type + '/read', scope), resource_type)
            self.assertFalse(allowed('principal-preview', resource_type + '/write', scope), resource_type)
        self.assertFalse(allowed('principal-preview', 'Microsoft.Automation/automationAccounts/jobs/write', scope))
        self.assertFalse(allowed('principal-preview', 'Microsoft.Automation/automationAccounts/listKeys/action', scope))

    def test_writers_can_manage_types_and_publish_only_in_their_own_group(self):
        allowed = self.permissions()
        for environment, other in [('dev', 'test'), ('test', 'prod'), ('prod', 'dev')]:
            principal = 'principal-' + environment
            scope = f'/subscriptions/test-subscription/resourceGroups/rg-security-automation-{environment}-bicep/providers/Microsoft.Automation/automationAccounts/account/runtimeEnvironments/runtime'
            for resource_type in self.managed_automation_types():
                for operation in ('read', 'write'):
                    self.assertTrue(allowed(principal, resource_type + '/' + operation, scope), resource_type)
                    self.assertFalse(allowed(principal, resource_type + '/' + operation,
                                             scope.replace(f'-{environment}-bicep', f'-{other}-bicep')), resource_type)
            self.assertTrue(allowed(principal, 'Microsoft.Automation/automationAccounts/runbooks/publish/action', scope))
            for action in ('jobs/read', 'jobs/write', 'runbooks/delete', 'schedules/read', 'schedules/write', 'listKeys/action',
                           'runbooks/draft/testJob/write', 'runbooks/draft/testJob/resume/action',
                           'runtimeEnvironments/delete', 'runtimeEnvironments/packages/delete',
                           'credentials/read', 'credentials/write', 'agentRegistrationInformation/read'):
                self.assertFalse(allowed(principal, 'Microsoft.Automation/automationAccounts/' + action, scope), action)

    def test_test_identity_cannot_be_shared_with_another_environment(self):
        self.env['TEST_CLIENT_ID'] = self.env['PRODUCTION_CLIENT_ID']
        result = self.run_bootstrap()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('separate preview, development, test and production', result.stderr)
        state = json.loads(self.state_path.read_text())
        self.assertEqual(state['roles'], {})
        self.assertEqual(state['assignments'], [])

    def test_test_identity_is_required_before_any_mutation(self):
        del self.env['TEST_CLIENT_ID']
        result = self.run_bootstrap()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('TEST_CLIENT_ID', result.stderr)
        self.assertEqual(json.loads(self.state_path.read_text())['calls'], [])

    def test_environments_cannot_share_a_resource_group(self):
        path = self.root / '.build/bicep/parameters/main.test.json'
        parameters = json.loads(path.read_text())
        parameters['parameters']['resourceGroups']['value'][0]['name'] = 'RG-SECURITY-AUTOMATION-DEV-BICEP'
        path.write_text(json.dumps(parameters))
        result = self.run_bootstrap()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('different resource group', result.stderr)
        state = json.loads(self.state_path.read_text())
        self.assertEqual(state['roles'], {})
        self.assertEqual(state['assignments'], [])
        self.assertFalse(any(call[:2] == ['group', 'create'] for call in state['calls']))

    def test_rerun_updates_existing_roles_without_reassigning_identities(self):
        # Model an existing deployment that predates runtime support, then rerun
        # with current role templates. The role IDs and assignments must survive.
        originals = {}
        for name in ('preview-role.json', 'environment-deployer-role.json'):
            path = self.root / 'infra/rbac' / name
            originals[path] = path.read_text()
            role = json.loads(originals[path])
            role['Actions'] = [action for action in role['Actions']
                               if '/runtimeEnvironments/' not in action and '/automationAccounts/*/' not in action]
            path.write_text(json.dumps(role))
        result = self.run_bootstrap()
        self.assertEqual(result.returncode, 0, result.stderr)
        before = json.loads(self.state_path.read_text())
        for path, content in originals.items():
            path.write_text(content)
        allowed = self.permissions()
        after = json.loads(self.state_path.read_text())
        self.assertEqual(before['roles'], after['roles'])
        self.assertEqual(before['assignments'], after['assignments'])
        scope = '/subscriptions/test-subscription/resourceGroups/rg-security-automation-dev-bicep'
        self.assertTrue(allowed('principal-preview', 'Microsoft.Automation/automationAccounts/runtimeEnvironments/read', scope))
        self.assertTrue(allowed('principal-dev', 'Microsoft.Automation/automationAccounts/runtimeEnvironments/write', scope))

    def test_unregistered_runtime_literals_are_rejected_before_cloud_mutations(self):
        role_path = self.root / 'infra/rbac/preview-role.json'
        role = json.loads(role_path.read_text())
        role['Actions'].append('Microsoft.Automation/automationAccounts/runtimeEnvironments/read')
        role_path.write_text(json.dumps(role))
        result = self.run_bootstrap()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('unsupported Automation', result.stderr)
        state = json.loads(self.state_path.read_text())
        self.assertEqual(state['roles'], {})
        self.assertEqual(state['assignments'], [])
        self.assertFalse(any(call[:2] == ['group', 'create'] for call in state['calls']))

    def test_partial_wildcards_are_rejected_before_cloud_mutations(self):
        role_path = self.root / 'infra/rbac/preview-role.json'
        role = json.loads(role_path.read_text())
        role['Actions'].append('Microsoft.Automation/automationAccounts/r*/read')
        role_path.write_text(json.dumps(role))
        result = self.run_bootstrap()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('wildcards must occupy an entire path segment', result.stderr)
        state = json.loads(self.state_path.read_text())
        self.assertEqual(state['roles'], {})
        self.assertEqual(state['assignments'], [])
        self.assertFalse(any(call[:2] == ['group', 'create'] for call in state['calls']))

    def test_removing_job_exclusion_is_rejected_before_cloud_mutations(self):
        role_path = self.root / 'infra/rbac/environment-deployer-role.json'
        role = json.loads(role_path.read_text())
        role['NotActions'].remove('Microsoft.Automation/automationAccounts/jobs/*')
        role_path.write_text(json.dumps(role))
        result = self.run_bootstrap()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('outside the deployment policy', result.stderr)
        state = json.loads(self.state_path.read_text())
        self.assertEqual(state['roles'], {})
        self.assertEqual(state['assignments'], [])

    def test_new_provider_resource_category_requires_review_before_bootstrap(self):
        catalog = json.loads(Path(self.env['AZ_BOOTSTRAP_OPERATIONS']).read_text())
        catalog.append('Microsoft.Automation/automationAccounts/newCapability/write')
        path = self.root / 'new-operations.json'
        path.write_text(json.dumps(catalog))
        self.env['AZ_BOOTSTRAP_OPERATIONS'] = str(path)
        result = self.run_bootstrap()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('outside the deployment policy', result.stderr)
        state = json.loads(self.state_path.read_text())
        self.assertEqual(state['roles'], {})
        self.assertEqual(state['assignments'], [])


if __name__ == '__main__':
    unittest.main()
