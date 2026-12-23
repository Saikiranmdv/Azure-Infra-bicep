"""Verify that a deployment cannot accidentally use another environment's parameters."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/check-deployment-target.sh'


class DeploymentTargetTests(unittest.TestCase):
    def run_check(self, environment, parameters, ref, compiled_environment):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for label in ('dev', 'test', 'prod'):
                path = root / f'.build/bicep/parameters/main.{label}.json'
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps({'parameters': {'environment': {'value': compiled_environment}}}))
            return subprocess.run(['bash', str(SCRIPT), environment, parameters, ref],
                                  cwd=root, env=os.environ, capture_output=True, text=True)

    def test_development_can_use_only_dev_branch_and_parameters(self):
        result = self.run_check('development', 'infra/bicep/parameters/main.dev.bicepparam', 'refs/heads/dev', 'dev')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_production_can_use_only_main_branch_and_parameters(self):
        result = self.run_check('production', 'infra/bicep/parameters/main.prod.bicepparam', 'refs/heads/main', 'prod')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_test_can_use_only_test_branch_and_parameters(self):
        result = self.run_check('test', 'infra/bicep/parameters/main.test.bicepparam', 'refs/heads/test', 'test')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_test_feature_push_uses_only_test_parameters(self):
        result = self.run_check('test', 'infra/bicep/parameters/main.test.bicepparam', 'refs/heads/feature/test/new-resource', 'test')
        self.assertEqual(result.returncode, 0, result.stderr)
        result = self.run_check('test', 'infra/bicep/parameters/main.prod.bicepparam', 'refs/heads/feature/test/new-resource', 'prod')
        self.assertNotEqual(result.returncode, 0)

    def test_test_rejects_other_feature_names_and_nested_names(self):
        for ref in ('refs/heads/feature/dev/new-resource', 'refs/heads/feature/test',
                    'refs/heads/feature/test/new-resource/nested', 'refs/heads/main'):
            with self.subTest(ref=ref):
                result = self.run_check('test', 'infra/bicep/parameters/main.test.bicepparam', ref, 'test')
                self.assertNotEqual(result.returncode, 0)

    def test_test_feature_cannot_use_the_production_identity_context(self):
        result = self.run_check('production', 'infra/bicep/parameters/main.prod.bicepparam', 'refs/heads/feature/test/new-resource', 'prod')
        self.assertNotEqual(result.returncode, 0)

    def test_test_rejects_wrong_branch_parameters_or_compiled_environment(self):
        for parameters, ref, label in [
            ('main.test.bicepparam', 'refs/heads/dev', 'test'),
            ('main.prod.bicepparam', 'refs/heads/test', 'prod'),
            ('main.test.bicepparam', 'refs/heads/test', 'dev'),
        ]:
            with self.subTest(parameters=parameters, ref=ref, label=label):
                result = self.run_check('test', 'infra/bicep/parameters/' + parameters, ref, label)
                self.assertNotEqual(result.returncode, 0)

    def test_production_rejects_test_parameters(self):
        result = self.run_check('production', 'infra/bicep/parameters/main.test.bicepparam', 'refs/heads/main', 'test')
        self.assertNotEqual(result.returncode, 0)

    def test_feature_branch_cannot_request_deployment(self):
        result = self.run_check('development', 'infra/bicep/parameters/main.dev.bicepparam', 'refs/heads/feature/test', 'dev')
        self.assertNotEqual(result.returncode, 0)

    def test_dev_branch_cannot_use_production_environment(self):
        result = self.run_check('production', 'infra/bicep/parameters/main.prod.bicepparam', 'refs/heads/dev', 'prod')
        self.assertNotEqual(result.returncode, 0)

    def test_development_cannot_use_production_parameters(self):
        result = self.run_check('development', 'infra/bicep/parameters/main.prod.bicepparam', 'refs/heads/dev', 'prod')
        self.assertNotEqual(result.returncode, 0)

    def test_compiled_environment_must_match_even_if_filename_is_correct(self):
        result = self.run_check('development', 'infra/bicep/parameters/main.dev.bicepparam', 'refs/heads/dev', 'prod')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('compiled environment', result.stderr)

    def test_unknown_environment_is_rejected(self):
        result = self.run_check('staging', 'infra/bicep/parameters/main.dev.bicepparam', 'refs/heads/dev', 'dev')
        self.assertNotEqual(result.returncode, 0)


if __name__ == '__main__':
    unittest.main()
