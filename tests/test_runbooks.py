"""Exercise source validation, target isolation and asynchronous ARM publication."""
from copy import deepcopy
import importlib.util
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('runbook_publisher', ROOT / 'scripts/runbooks.py')
RUNBOOKS = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(RUNBOOKS)
SHA = 'a' * 40
ACCOUNT = '/subscriptions/test-sub/resourceGroups/dev-rg/providers/Microsoft.Automation/automationAccounts/dev-account'


class FakeAzure:
    """The first published read is stale; the second returns the uploaded source."""
    def __init__(self, fail_upload=False, fail_publish=False):
        self.calls = []
        self.content = b''
        self.properties = {}
        self.reads = 0
        self.fail_upload = fail_upload
        self.fail_publish = fail_publish

    def request(self, method, path, body=None, content_type='application/json'):
        self.calls.append((method, path, body, content_type))
        if method == 'PUT' and path.endswith('/draft/content'):
            if self.fail_upload:
                raise RUNBOOKS.AzureError(403, method, path)
            self.content = body
        elif method == 'PUT':
            self.properties = body['properties']
        elif method == 'GET' and path.endswith('/draft/content'):
            return self.content
        elif method == 'GET' and path.endswith('/content'):
            self.reads += 1
            return b'old source' if self.reads == 1 else self.content.replace(b'\n', b'\r\n')
        return b''

    def get_json(self, path):
        self.calls.append(('GET', path, None, None))
        return {'properties': {**self.properties, 'state': 'Published',
                               'provisioningState': 'Failed' if self.fail_publish else 'Succeeded'}}


class RunbookTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        shutil.copytree(ROOT / 'runbooks', self.root / 'runbooks')
        self.manifest_path = self.root / 'runbooks/manifest.json'
        self.manifest = json.loads(self.manifest_path.read_text())
        self.target = {'id': ACCOUNT, 'location': 'eastus', 'environment': 'dev'}

    def load(self):
        self.manifest_path.write_text(json.dumps(self.manifest))
        return RUNBOOKS.load_manifest(self.root)

    def test_case_insensitive_duplicate_names_are_rejected(self):
        duplicate = deepcopy(self.manifest['runbooks'][0])
        duplicate['name'] = duplicate['name'].lower()
        self.manifest['runbooks'].append(duplicate)
        with self.assertRaisesRegex(ValueError, 'Duplicate runbook'):
            self.load()

    def test_path_traversal_is_rejected(self):
        self.manifest['runbooks'][0]['source'] = 'powershell/../../README.md'
        with self.assertRaisesRegex(ValueError, 'traverse'):
            self.load()

    def test_symlink_cannot_publish_outside_runbooks_directory(self):
        outside = self.root / 'private.ps1'
        outside.write_text('confidential')
        source = self.root / 'runbooks' / self.manifest['runbooks'][0]['source']
        source.unlink()
        source.symlink_to(outside)
        with self.assertRaisesRegex(ValueError, 'unsafe source'):
            self.load()

    def test_unregistered_sources_are_rejected(self):
        (self.root / 'runbooks/powershell/Forgotten.ps1').write_text('Write-Output test')
        with self.assertRaisesRegex(ValueError, 'listed exactly once'):
            self.load()

    def test_runtime_and_source_extension_must_match(self):
        self.manifest['runtimeEnvironments'][0].update(language='Python', version='3.10')
        with self.assertRaisesRegex(ValueError, 'extension'):
            self.load()

    def test_packages_must_use_pinned_versions(self):
        self.manifest['runtimeEnvironments'][0]['defaultPackages'] = {'Az': 'latest'}
        with self.assertRaisesRegex(ValueError, 'pinned'):
            self.load()

    def test_python_is_parsed_without_executing_code(self):
        self.manifest['runtimeEnvironments'].append({'name': 'Python-310', 'language': 'Python',
                                                    'version': '3.10', 'defaultPackages': {}})
        source = self.root / 'runbooks/python/Example.py'
        source.parent.mkdir()
        source.write_text('raise RuntimeError("must never execute during validation")\n')
        self.manifest['runbooks'].append({'name': 'Example', 'source': 'python/Example.py',
                                          'runtimeEnvironment': 'Python-310', 'description': 'Example'})
        self.assertEqual(len(self.load()), 2)
        source.write_text('def broken(:\n')
        with self.assertRaises(SyntaxError):
            self.load()

    def test_publish_waits_for_correct_content_and_never_starts_jobs(self):
        client = FakeAzure()
        self.target['location'] = 'eastus2'
        with patch.object(RUNBOOKS.time, 'sleep'):
            RUNBOOKS.publish(self.root, self.load(), SHA, self.target, client)
        self.assertEqual(client.reads, 2)
        report = RUNBOOKS.read_json(self.root / '.build/reports/runbooks-publish.json')
        self.assertEqual(report['status'], 'Succeeded')
        self.assertEqual(report['runbooks'][0]['status'], 'Published')
        writes = [(method, path) for method, path, _, _ in client.calls if method != 'GET']
        self.assertEqual([method for method, _ in writes], ['PUT', 'PUT', 'POST'])
        self.assertTrue(all(path.startswith(ACCOUNT + '/runbooks/') for _, path in writes))
        self.assertTrue(writes[-1][1].endswith('/publish'))
        body = client.calls[0][2]
        self.assertEqual(body['location'], 'eastus2')
        self.assertEqual(body['tags']['SourceCommit'], SHA)
        self.assertEqual(body['tags']['Environment'], 'dev')

    def test_denied_upload_cannot_publish_or_report_success(self):
        client = FakeAzure(fail_upload=True)
        with self.assertRaises(RUNBOOKS.AzureError):
            RUNBOOKS.publish(self.root, self.load(), SHA, self.target, client)
        self.assertFalse(any(call[0] == 'POST' for call in client.calls))
        report = RUNBOOKS.read_json(self.root / '.build/reports/runbooks-publish.json')
        self.assertEqual(report['status'], 'Failed')
        self.assertEqual(report['runbooks'][0]['status'], 'Uploading')

    def test_failed_async_publication_stops_with_partial_evidence(self):
        client = FakeAzure(fail_publish=True)
        with self.assertRaisesRegex(ValueError, 'provisioning failed'):
            RUNBOOKS.publish(self.root, self.load(), SHA, self.target, client)
        report = RUNBOOKS.read_json(self.root / '.build/reports/runbooks-publish.json')
        self.assertEqual(report['status'], 'Failed')
        self.assertEqual(report['runbooks'][0]['status'], 'Publishing')

    def test_changed_source_cannot_be_published_with_old_hash(self):
        records = self.load()
        source = self.root / 'runbooks' / records[0]['source']
        source.write_text('Write-Output changed\n')
        client = FakeAzure()
        with self.assertRaisesRegex(ValueError, 'changed after validation'):
            RUNBOOKS.publish(self.root, records, SHA, self.target, client)
        self.assertEqual(client.calls, [])

    def target_evidence(self):
        scripts = self.root / 'scripts'
        scripts.mkdir()
        shutil.copy(ROOT / 'scripts/check-deployment-target.sh', scripts)
        parameters = self.root / '.build/bicep/parameters/main.dev.json'
        parameters.parent.mkdir(parents=True)
        parameters.write_text(json.dumps({'parameters': {'environment': {'value': 'dev'},
            'resourceGroups': {'value': [{'name': 'dev-rg', 'location': 'eastus'}]},
            'automationAccountName': {'value': 'dev-account'}}}))
        report = self.root / '.build/reports/deployment.json'
        report.parent.mkdir(parents=True)
        report.write_text(json.dumps({'id': '/subscriptions/test-sub/providers/Microsoft.Resources/deployments/current-run',
            'properties': {'provisioningState': 'Succeeded', 'outputs': {
                'automationAccountId': {'value': ACCOUNT}, 'resourceGroupName': {'value': 'dev-rg'},
                'location': {'value': 'eastus'}, 'automationAccountRegion': {'value': 'eastus'}}}}))
        return report

    def test_target_comes_from_successful_matching_infrastructure_deployment(self):
        self.target_evidence()
        with patch.dict(os.environ, {'PARAMETER_FILE': 'infra/bicep/parameters/main.dev.bicepparam', 'GITHUB_REF': 'refs/heads/dev'}):
            self.assertEqual(RUNBOOKS.deployment_target(self.root, 'development', 'test-sub', 'current-run'), self.target)

    def test_test_runbooks_target_the_test_account_and_group(self):
        report = self.target_evidence()
        parameters = self.root / '.build/bicep/parameters/main.test.json'
        parameters.write_text(json.dumps({'parameters': {
            'environment': {'value': 'test'},
            'resourceGroups': {'value': [{'name': 'test-rg', 'location': 'eastus'}]},
            'automationAccountName': {'value': 'test-account'},
            'automationAccountLocation': {'value': 'eastus2'}}}))
        data = RUNBOOKS.read_json(report)
        account = ACCOUNT.replace('/dev-rg/', '/test-rg/').replace('/dev-account', '/test-account')
        data['properties']['outputs']['automationAccountId']['value'] = account
        data['properties']['outputs']['resourceGroupName']['value'] = 'test-rg'
        data['properties']['outputs']['automationAccountRegion']['value'] = 'eastus2'
        report.write_text(json.dumps(data))
        for ref in ('refs/heads/test', 'refs/heads/feature/test/new-resource'):
            with self.subTest(ref=ref), patch.dict(os.environ, {
                    'PARAMETER_FILE': 'infra/bicep/parameters/main.test.bicepparam', 'GITHUB_REF': ref}):
                target = RUNBOOKS.deployment_target(self.root, 'test', 'test-sub', 'current-run')
                self.assertEqual(target, {'id': account, 'location': 'eastus2', 'environment': 'test'})

    def test_wrong_account_region_is_rejected(self):
        report = self.target_evidence()
        data = RUNBOOKS.read_json(report)
        data['properties']['outputs']['automationAccountRegion']['value'] = 'eastus2'
        report.write_text(json.dumps(data))
        with patch.dict(os.environ, {'PARAMETER_FILE': 'infra/bicep/parameters/main.dev.bicepparam', 'GITHUB_REF': 'refs/heads/dev'}):
            with self.assertRaisesRegex(ValueError, 'Account region'):
                RUNBOOKS.deployment_target(self.root, 'development', 'test-sub', 'current-run')

    def test_wrong_resource_group_region_is_rejected(self):
        report = self.target_evidence()
        data = RUNBOOKS.read_json(report)
        data['properties']['outputs']['location']['value'] = 'eastus2'
        report.write_text(json.dumps(data))
        with patch.dict(os.environ, {'PARAMETER_FILE': 'infra/bicep/parameters/main.dev.bicepparam', 'GITHUB_REF': 'refs/heads/dev'}):
            with self.assertRaisesRegex(ValueError, 'Resource group region'):
                RUNBOOKS.deployment_target(self.root, 'development', 'test-sub', 'current-run')

    def test_stale_or_cross_subscription_infrastructure_evidence_is_rejected(self):
        self.target_evidence()
        with patch.dict(os.environ, {'PARAMETER_FILE': 'infra/bicep/parameters/main.dev.bicepparam', 'GITHUB_REF': 'refs/heads/dev'}):
            for subscription, name in [('other-sub', 'current-run'), ('test-sub', 'old-run')]:
                with self.assertRaisesRegex(ValueError, 'another run/subscription'):
                    RUNBOOKS.deployment_target(self.root, 'development', subscription, name)

    def test_failed_infrastructure_prevents_publication(self):
        report = self.target_evidence()
        data = RUNBOOKS.read_json(report)
        data['properties']['provisioningState'] = 'Failed'
        report.write_text(json.dumps(data))
        with patch.dict(os.environ, {'PARAMETER_FILE': 'infra/bicep/parameters/main.dev.bicepparam', 'GITHUB_REF': 'refs/heads/dev'}):
            with self.assertRaisesRegex(ValueError, 'must succeed'):
                RUNBOOKS.deployment_target(self.root, 'development', 'test-sub', 'current-run')

    def test_wrong_account_output_is_rejected(self):
        report = self.target_evidence()
        data = RUNBOOKS.read_json(report)
        data['properties']['outputs']['automationAccountId']['value'] = ACCOUNT.replace('dev-rg', 'prod-rg')
        report.write_text(json.dumps(data))
        with patch.dict(os.environ, {'PARAMETER_FILE': 'infra/bicep/parameters/main.dev.bicepparam', 'GITHUB_REF': 'refs/heads/dev'}):
            with self.assertRaisesRegex(ValueError, 'does not match this environment'):
                RUNBOOKS.deployment_target(self.root, 'development', 'test-sub', 'current-run')


class AzureTransportTests(unittest.TestCase):
    def client(self):
        client = RUNBOOKS.AzureClient.__new__(RUNBOOKS.AzureClient)
        client.subscription = 'test-sub'
        client.token = 'never-print-this-token'
        client.opener = Mock()
        return client

    def test_cross_host_and_cross_subscription_urls_never_receive_token(self):
        client = self.client()
        for url in ('https://example.com/subscriptions/test-sub/operation',
                    'https://management.azure.com/subscriptions/production/operation',
                    'http://management.azure.com/subscriptions/test-sub/operation'):
            with self.assertRaisesRegex(ValueError, 'selected subscription'):
                client.open('GET', url)
        client.opener.open.assert_not_called()

    def test_async_location_is_polled_until_terminal_success(self):
        client = self.client()
        location = RUNBOOKS.ARM + ACCOUNT + '/runbooks/Example/operationResults/123?api-version=2024-10-23'
        client.open = Mock(side_effect=[(202, {'Location': location}, b''), (202, {}, b''), (204, {}, b'')])
        with patch.object(RUNBOOKS.time, 'sleep'):
            client.request('POST', ACCOUNT + '/runbooks/Example/publish')
        self.assertEqual(client.open.call_count, 3)
        self.assertEqual(client.open.call_args.args[:2], ('GET', location))

    def test_async_failure_is_not_treated_as_successful_http_response(self):
        client = self.client()
        location = RUNBOOKS.ARM + ACCOUNT + '/runbooks/Example/draft/operationResults/123'
        client.open = Mock(side_effect=[(202, {'Azure-AsyncOperation': location}, b''),
                                        (200, {}, b'{"status":"Failed"}')])
        with self.assertRaisesRegex(ValueError, 'ARM operation failed'):
            client.request('PUT', ACCOUNT + '/runbooks/Example/draft/content', b'script', 'text/plain')

    def test_polling_denied_access_fails_immediately(self):
        check = Mock(side_effect=RUNBOOKS.AzureError(403, 'GET', ACCOUNT))
        with self.assertRaises(RUNBOOKS.AzureError):
            RUNBOOKS.poll(check, 'publication', timeout=0)
        self.assertEqual(check.call_count, 1)

    def test_polling_mismatch_times_out(self):
        with self.assertRaises(TimeoutError):
            RUNBOOKS.poll(lambda: False, 'published content', timeout=0)


if __name__ == '__main__':
    unittest.main()
