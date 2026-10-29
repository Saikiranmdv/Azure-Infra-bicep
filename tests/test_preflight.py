"""Safety policy tests; Azure is replaced with a deterministic local fake."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('what_if', ROOT / 'scripts/summarize-what-if.py')
WHAT_IF = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(WHAT_IF)


class WhatIfPolicyTests(unittest.TestCase):
    def render(self, response):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'input.json'
            output = Path(directory) / 'summary.md'
            source.write_text(json.dumps(response))
            WHAT_IF.summarize(source, output)
            return output.read_text()

    def test_successful_empty_preview_reports_no_changes(self):
        self.assertIn('No resource changes predicted', self.render({'status': 'Succeeded', 'changes': []}))

    def test_wrapped_response_is_supported(self):
        response = {'properties': {'status': 'Succeeded', 'changes': [{'changeType': 'Create', 'resourceId': '/rg/new'}]}}
        self.assertIn('Create: 1', self.render(response))

    def test_failed_incomplete_or_unknown_response_never_reports_success(self):
        responses = [
            {'status': 'Failed', 'changes': []},
            {'status': 'Succeeded'},
            {'changes': []},
            {'status': 'Succeeded', 'changes': None},
            {'status': 'Succeeded', 'changes': [], 'error': {'message': 'denied'}},
            {'status': 'Succeeded', 'changes': [{'changeType': 'Unexpected'}]},
        ]
        for response in responses:
            with self.subTest(response=response), self.assertRaises(ValueError):
                self.render(response)

    def test_deletions_and_unsupported_changes_block(self):
        for kind in ('Delete', 'Unsupported'):
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                self.render({'status': 'Succeeded', 'changes': [{'changeType': kind}]})

    def test_summary_is_bounded_and_resource_content_is_escaped(self):
        response = {'status': 'Succeeded', 'changes': [
            {'changeType': 'Create', 'resourceId': '<script>unsafe</script>' + 'x' * 1000}
            for _ in range(500)
        ]}
        output = self.render(response)
        self.assertLess(len(output), 45000)
        self.assertNotIn('<script>', output)
        self.assertIn('&lt;script&gt;', output)


class DeploymentFailureTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        shutil.copytree(ROOT / 'scripts', self.root / 'scripts')
        (self.root / '.build/bicep/parameters').mkdir(parents=True)
        (self.root / '.build/bicep/main.json').write_text('{}')
        (self.root / '.build/bicep/parameters/main.prod.json').write_text('{}')
        (self.root / '.build/reports').mkdir(parents=True)
        (self.root / 'bin').mkdir()
        fake = self.root / 'bin/az'
        fake.write_text('''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
with Path(os.environ['AZ_TEST_LOG']).open('a') as log:
    log.write(json.dumps(args) + '\\n')
if args[:2] == ['account', 'show']:
    sys.exit(0)
operation = args[2]
if os.environ.get('AZ_TEST_FAIL') == operation:
    print('Azure preflight denied', file=sys.stderr)
    sys.exit(17)
if operation == 'what-if':
    kind = os.environ.get('AZ_TEST_CHANGE', 'Create')
    print(json.dumps({'status': 'Succeeded', 'changes': [{'changeType': kind, 'resourceId': '/test/rg'}]}))
elif operation == 'create':
    print(json.dumps({'properties': {'provisioningState': os.environ.get('AZ_TEST_STATE', 'Succeeded')}}))
else:
    print('{}')
''')
        fake.chmod(0o755)
        self.environment = {
            **os.environ,
            'PATH': str(self.root / 'bin') + os.pathsep + os.environ['PATH'],
            'AZ_TEST_LOG': str(self.root / 'az.log'),
            'AZURE_SUBSCRIPTION_ID': 'test-subscription',
            'DEPLOYMENT_LOCATION': 'eastus',
            'DEPLOYMENT_NAME': 'test-deployment',
            'PARAMETER_FILE': 'infra/bicep/parameters/main.prod.bicepparam',
            'VALIDATION_LEVEL': 'ProviderNoRbac',
        }

    def run_script(self, script, *arguments):
        return subprocess.run(['bash', str(self.root / 'scripts' / script), *arguments],
                              env=self.environment, capture_output=True, text=True)

    def operations(self):
        return [json.loads(line) for line in (self.root / 'az.log').read_text().splitlines()]

    def test_azure_what_if_failure_is_propagated_and_stale_summary_is_removed(self):
        summary = self.root / '.build/reports/what-if.md'
        summary.write_text('stale successful preview')
        self.environment['AZ_TEST_FAIL'] = 'what-if'
        result = self.run_script('validate.sh', 'what-if')
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertFalse(summary.exists())

    def test_failed_validation_prevents_deployment(self):
        self.environment['AZ_TEST_FAIL'] = 'validate'
        result = self.run_script('deploy.sh')
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertFalse(any(args[:3] == ['deployment', 'sub', 'create'] for args in self.operations()))

    def test_unsafe_preview_prevents_deployment(self):
        self.environment['AZ_TEST_CHANGE'] = 'Delete'
        result = self.run_script('deploy.sh')
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertFalse(any(args[:3] == ['deployment', 'sub', 'create'] for args in self.operations()))

    def test_failed_terminal_state_is_rejected_even_with_zero_cli_exit(self):
        self.environment['AZ_TEST_STATE'] = 'Failed'
        result = self.run_script('deploy.sh')
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn('did not succeed', result.stderr)

    def test_success_requires_fresh_preflight_and_full_permission_validation(self):
        result = self.run_script('deploy.sh')
        self.assertEqual(result.returncode, 0, result.stderr)
        operations = [args for args in self.operations() if args[:2] == ['deployment', 'sub']]
        self.assertEqual([args[2] for args in operations], ['validate', 'what-if', 'create'])
        for args in operations:
            self.assertEqual(args[args.index('--validation-level') + 1], 'Provider')


if __name__ == '__main__':
    unittest.main()
