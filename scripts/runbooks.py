#!/usr/bin/env python3
"""Validate versioned sources, or publish via ARM using the existing Azure CLI login.

No third-party Python packages, storage SAS, GitHub PAT or Azure CLI extensions are
needed. Bicep owns runtimes; this script alone owns runbook metadata and content.
"""
import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.error import HTTPError
from urllib.parse import quote, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
API_VERSION = '2024-10-23'
ARM = 'https://management.azure.com'
NAME = re.compile(r'[A-Za-z][A-Za-z0-9_-]{0,62}\Z')
RUNTIMES = {('PowerShell', '7.4'): ('PowerShell', '.ps1'),
            ('Python', '3.10'): ('Python3', '.py')}


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def source_hash(content):
    # Automation may normalize BOM/line endings while storing text. Preserve all
    # other whitespace, including the final newline, when verifying the upload.
    text = content.decode('utf-8-sig').replace('\r\n', '\n')
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def load_manifest(root):
    manifest = read_json(root / 'runbooks/manifest.json')
    require(set(manifest) == {'schemaVersion', 'runtimeEnvironments', 'runbooks'}, 'Unexpected manifest fields.')
    require(manifest['schemaVersion'] == 1, 'Unsupported runbook manifest schemaVersion.')
    require(isinstance(manifest['runtimeEnvironments'], list) and manifest['runtimeEnvironments'], 'Declare at least one runtime.')
    runtimes = {}
    for runtime in manifest['runtimeEnvironments']:
        require(set(runtime) == {'name', 'language', 'version', 'defaultPackages'}, 'Unexpected runtime fields.')
        name = runtime['name']
        require(isinstance(name, str) and NAME.fullmatch(name), 'Invalid runtime name.')
        require(name.lower() not in runtimes, f'Duplicate runtime: {name}')
        require((runtime['language'], runtime['version']) in RUNTIMES, f'Unsupported runtime for {name}.')
        packages = runtime['defaultPackages']
        require(isinstance(packages, dict), 'defaultPackages must be an object.')
        require(runtime['language'] == 'PowerShell' or not packages, 'Python runtimes do not support defaultPackages.')
        for package, version in packages.items():
            require(NAME.fullmatch(package) and isinstance(version, str) and re.fullmatch(r'\d+\.\d+\.\d+', version),
                    'Default package versions must be pinned to major.minor.patch.')
        runtimes[name.lower()] = runtime
    require(isinstance(manifest['runbooks'], list), 'runbooks must be an array.')
    records, names, sources = [], set(), set()
    source_root = (root / 'runbooks').resolve()
    for entry in manifest['runbooks']:
        require(set(entry) == {'name', 'source', 'runtimeEnvironment', 'description'}, 'Unexpected runbook fields.')
        name = entry['name']
        require(isinstance(name, str) and NAME.fullmatch(name), 'Invalid runbook name.')
        require(name.lower() not in names, f'Duplicate runbook: {name}')
        names.add(name.lower())
        runtime = runtimes.get(str(entry['runtimeEnvironment']).lower())
        require(runtime is not None and entry['runtimeEnvironment'] == runtime['name'], f'Unknown runtime for {name}.')
        runbook_type, suffix = RUNTIMES[(runtime['language'], runtime['version'])]
        source = entry['source']
        require(isinstance(source, str) and re.fullmatch(r'(powershell|python)/[A-Za-z0-9_./-]+', source), 'Invalid source path.')
        relative = Path(source)
        require('..' not in relative.parts, 'Runbook sources must not traverse directories.')
        path = (source_root / relative).resolve()
        require(source_root in path.parents and path.is_file(), f'Missing or unsafe source: {source}')
        require(path not in sources, f'Duplicate source: {source}')
        sources.add(path)
        require(path.suffix == suffix, f'Source extension does not match the runtime: {source}')
        require(isinstance(entry['description'], str) and 0 < len(entry['description']) <= 512, 'Provide a short description.')
        content = path.read_bytes()
        require(0 < len(content) <= 1024 * 1024, f'Source must be nonempty and at most 1 MiB: {source}')
        text = content.decode('utf-8-sig')
        require('\x00' not in text, f'Source must be text: {source}')
        if suffix == '.py':
            ast.parse(text, filename=source, feature_version=(3, 10))
        records.append({**entry, 'runbookType': runbook_type,
                        'sha256': source_hash(content), 'bytes': len(content)})
    discovered = {path.resolve() for folder in ('powershell', 'python')
                  for path in (source_root / folder).rglob('*') if path.suffix in ('.ps1', '.py')}
    require(discovered == sources, 'Every .ps1/.py source under powershell/ or python/ must be listed exactly once in the manifest.')
    return records


def commit_sha(root):
    sha = os.environ.get('GITHUB_SHA')
    if not sha:
        sha = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=root, text=True).strip()
    require(re.fullmatch(r'[0-9a-f]{40}', sha), 'Expected a full commit SHA.')
    return sha


def write_source_report(root, records, sha):
    reports = root / '.build/reports'
    reports.mkdir(parents=True, exist_ok=True)
    (reports / 'runbooks-source.json').write_text(json.dumps({'commit': sha, 'runbooks': records}, indent=2) + '\n')
    lines = ['## Runbook sources to publish', '', f'Commit: `{sha}`', '',
             'Review the source diff in the PR. Bicep what-if does not show script behavior.', '',
             '| Runbook | Repository source | Runtime | SHA-256 (normalized UTF-8 text) |',
             '| --- | --- | --- | --- |']
    for entry in records:
        lines.append(f"| {entry['name']} | runbooks/{entry['source']} | {entry['runtimeEnvironment']} | `{entry['sha256']}` |")
    lines += ['', 'Publishing makes code available; it does not start a job or create a schedule.', '']
    (reports / 'runbooks-source.md').write_text('\n'.join(lines), encoding='utf-8')


def deployment_target(root, environment, subscription, deployment_name):
    require(environment in ('development', 'test', 'production'), 'Select development, test or production.')
    label = {'development': 'dev', 'test': 'test', 'production': 'prod'}[environment]
    parameter_file = f'infra/bicep/parameters/main.{label}.bicepparam'
    require(os.environ.get('PARAMETER_FILE') == parameter_file, 'Wrong parameter file for runbook publishing.')
    # Reuse the same branch/parameter guard as infrastructure deployments.
    subprocess.run(['bash', 'scripts/check-deployment-target.sh', environment, parameter_file,
                    os.environ.get('GITHUB_REF', '')], cwd=root, check=True)
    parameters = read_json(root / f'.build/bicep/parameters/main.{label}.json')['parameters']
    group = parameters['resourceGroups']['value'][0]
    account = parameters['automationAccountName']['value']
    account_location = parameters.get('automationAccountLocation', {}).get('value', group['location'])
    report = read_json(root / '.build/reports/deployment.json')
    expected_deployment = f'/subscriptions/{subscription}/providers/Microsoft.Resources/deployments/{deployment_name}'
    require(report.get('id', '').lower() == expected_deployment.lower(), 'Deployment evidence belongs to another run/subscription.')
    properties = report['properties']
    require(properties.get('provisioningState') == 'Succeeded', 'Infrastructure must succeed before publishing.')
    outputs = properties['outputs']
    account_id = (f'/subscriptions/{subscription}/resourceGroups/{group["name"]}'
                  f'/providers/Microsoft.Automation/automationAccounts/{account}')
    require(outputs['automationAccountId']['value'].lower() == account_id.lower(), 'Automation Account output does not match this environment.')
    require(outputs['resourceGroupName']['value'] == group['name'], 'Resource group output does not match this environment.')
    require(outputs['location']['value'] == group['location'], 'Resource group region does not match this environment.')
    require(outputs['automationAccountRegion']['value'] == account_location, 'Account region does not match this environment.')
    return {'id': account_id, 'location': account_location, 'environment': label}


class AzureError(RuntimeError):
    def __init__(self, status, method, path):
        self.status = status
        super().__init__(f'Azure ARM returned HTTP {status} for {method} {path}.')


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never forward the bearer token to a storage/content redirect.
        return None


class AzureClient:
    def __init__(self, subscription):
        result = subprocess.run(['az', 'account', 'get-access-token', '--subscription', subscription,
                                 '--resource', ARM + '/', '--output', 'json', '--only-show-errors'],
                                capture_output=True, text=True, check=True, timeout=60)
        token = json.loads(result.stdout)
        require(token.get('subscription', '').lower() == subscription.lower(), 'Azure token targets another subscription.')
        self.token = token['accessToken']  # Never log or persist credentials in reports.
        self.subscription = subscription
        self.opener = build_opener(NoRedirect)

    def open(self, method, url, body=None, content_type='application/json'):
        parsed = urlparse(url)
        require(parsed.scheme == 'https' and parsed.netloc == 'management.azure.com'
                and parsed.path.lower().startswith(f'/subscriptions/{self.subscription}/'.lower()),
                'ARM requests must remain within the selected subscription.')
        request = Request(url, data=body, method=method,
                          headers={'Authorization': 'Bearer ' + self.token, 'Content-Type': content_type})
        try:
            with self.opener.open(request, timeout=30) as response:
                return response.status, response.headers, response.read()
        except HTTPError as error:
            # Do not dump response bodies: they may echo submitted script content.
            raise AzureError(error.code, method, parsed.path) from None

    def request(self, method, path, body=None, content_type='application/json'):
        require(path.startswith('/subscriptions/'), 'ARM request must use a subscription resource path.')
        if isinstance(body, dict):
            body = json.dumps(body).encode('utf-8')
        status, headers, content = self.open(method, ARM + path + '?api-version=' + API_VERSION, body, content_type)
        if method in ('PUT', 'POST') and status == 202:
            operation_url = headers.get('Azure-AsyncOperation') or headers.get('Location')
            require(operation_url is not None, 'ARM accepted a write without an operation status URL.')

            def completed():
                code, _, result = self.open('GET', operation_url)
                operation = json.loads(result) if result else {}
                state = operation.get('status') or operation.get('properties', {}).get('provisioningState')
                require(state not in ('Failed', 'Canceled', 'Cancelled'), f'ARM operation failed for {path}.')
                if headers.get('Azure-AsyncOperation'):
                    return state == 'Succeeded'
                return code in (200, 201, 204) and state in (None, 'Succeeded')

            poll(completed, f'ARM operation on {path}')
        return content

    def get_json(self, path):
        return json.loads(self.request('GET', path))


def poll(check, description, timeout=300):
    deadline = time.monotonic() + timeout
    while True:
        try:
            if check():
                return
        except AzureError as error:
            # Eventual consistency and transient reads are bounded; denied access
            # and malformed responses fail immediately. Never retry a write here.
            if error.status not in (404, 409, 429, 500, 502, 503, 504):
                raise
        if time.monotonic() >= deadline:
            raise TimeoutError(f'Timed out waiting for {description}.')
        time.sleep(5)


def publish(root, records, sha, target, client):
    reports = root / '.build/reports'
    reports.mkdir(parents=True, exist_ok=True)
    evidence = {'commit': sha, 'automationAccountId': target['id'], 'status': 'InProgress', 'runbooks': []}
    try:
        for entry in records:
            result = {'name': entry['name'], 'source': entry['source'], 'sha256': entry['sha256'], 'status': 'Uploading'}
            evidence['runbooks'].append(result)
            path = target['id'] + '/runbooks/' + quote(entry['name'], safe='')
            content = (root / 'runbooks' / entry['source']).read_bytes()
            require(source_hash(content) == entry['sha256'], 'Runbook source changed after validation.')
            body = {'location': target['location'], 'properties': {
                'description': entry['description'], 'runbookType': entry['runbookType'],
                'runtimeEnvironment': entry['runtimeEnvironment'], 'draft': {},
                'logProgress': False, 'logVerbose': False}, 'tags': {
                'Environment': target['environment'], 'ManagedBy': 'github-actions',
                'Purpose': 'SecurityAutomation', 'SourceCommit': sha, 'SourceSha256': entry['sha256']}}
            client.request('PUT', path, body)
            client.request('PUT', path + '/draft/content', content, 'text/plain; charset=utf-8')
            # Both upload and publish are asynchronous ARM operations. Verify the
            # uploaded draft before publishing, and verify the published bytes too.
            poll(lambda: source_hash(client.request('GET', path + '/draft/content')) == entry['sha256'],
                 f"draft content for {entry['name']}")
            result['status'] = 'Publishing'
            client.request('POST', path + '/publish')

            def published():
                properties = client.get_json(path)['properties']
                state = properties.get('provisioningState')
                require(state not in ('Failed', 'Canceled'), f"Runbook provisioning failed: {entry['name']}")
                return (properties.get('state') == 'Published'
                        and state in (None, 'Succeeded')
                        and properties.get('runtimeEnvironment') == entry['runtimeEnvironment']
                        and source_hash(client.request('GET', path + '/content')) == entry['sha256'])

            poll(published, f"published content for {entry['name']}")
            result['status'] = 'Published'
            print(f"Published and verified: {entry['name']}")
        evidence['status'] = 'Succeeded'
    except Exception:
        evidence['status'] = 'Failed'
        raise
    finally:
        # A failed later runbook does not roll back earlier publishes. Retain the
        # partial result so operators can identify exactly where publication stopped.
        (reports / 'runbooks-publish.json').write_text(json.dumps(evidence, indent=2) + '\n')
        lines = ['## Runbook publication', '', f"Result: **{evidence['status']}**", '',
                 f"Account: `{target['id']}`", '', f'Commit: `{sha}`', '']
        lines += [f"- {item['name']}: **{item['status']}** (`{item['sha256']}`)" for item in evidence['runbooks']]
        (reports / 'runbooks-publish.md').write_text('\n'.join(lines) + '\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('validate', 'publish'))
    args = parser.parse_args()
    records = load_manifest(ROOT)
    sha = commit_sha(ROOT)
    write_source_report(ROOT, records, sha)
    if args.mode == 'publish':
        subscription = os.environ['AZURE_SUBSCRIPTION_ID']
        target = deployment_target(ROOT, os.environ['DEPLOYMENT_ENVIRONMENT'], subscription, os.environ['DEPLOYMENT_NAME'])
        publish(ROOT, records, sha, target, AzureClient(subscription))
    else:
        print(f'Runbook manifest, source paths and Python syntax passed ({len(records)} runbooks).')


if __name__ == '__main__':
    try:
        main()
    except (ValueError, KeyError, OSError, RuntimeError, SyntaxError, subprocess.SubprocessError) as error:
        print(f'ERROR: runbook operation failed: {error}', file=sys.stderr)
        sys.exit(1)
