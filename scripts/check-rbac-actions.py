#!/usr/bin/env python3
"""Reject unsupported Automation role actions against Azure's operation catalog.

An ARM resource type's read/write action is not necessarily a registered custom-role
action. Check explicit actions and wildcard patterns before changing any roles.
"""
from fnmatch import fnmatchcase
import json
from pathlib import Path
import sys

PREFIX = 'microsoft.automation/automationaccounts/'


def allowed_operation(operation, writer):
    if operation == PREFIX + 'read':
        return True
    if writer and operation == PREFIX + 'write':
        return True
    if not operation.startswith(PREFIX):
        return False
    child = operation[len(PREFIX):]
    if child.startswith('runbooks/draft/testjob/'):
        return False
    if not child.startswith(('runbooks/', 'runtimeenvironments/')):
        return False
    return (child.endswith('/read') or (writer and child.endswith('/write'))
            or (writer and child == 'runbooks/publish/action'))


def validate_action_syntax(action, filename, field):
    if (not isinstance(action, str) or not action or action.count('*') > 1
            or any(character in action for character in '?[]')
            or any(not part or ('*' in part and part != '*') for part in action.split('/'))):
        raise ValueError(f'{filename}: invalid {field} action syntax: {action}; '
                         'wildcards must occupy an entire path segment, with at most one wildcard.')


def validate(catalog, role_paths):
    if not isinstance(catalog, list) or not catalog or not all(isinstance(action, str) for action in catalog):
        raise ValueError('The Azure Automation operation catalog must be a nonempty array of action names.')
    operations = [action.lower() for action in catalog]
    for path in role_paths:
        role = json.loads(path.read_text())
        for field in ('Actions', 'NotActions'):
            for action in role[field]:
                validate_action_syntax(action, path.name, field)
                if action.lower().startswith('microsoft.automation/'):
                    if not any(fnmatchcase(operation, action.lower()) for operation in operations):
                        raise ValueError(f'{path.name}: unsupported Automation {field} entry: {action}')
        # Registered operations outside the intended account/runbook/runtime scope
        # must not slip through the full-segment wildcard. A newly registered child
        # category stops bootstrap until its exclusion has been reviewed and added.
        if path.name in ('preview-role.json', 'environment-deployer-role.json'):
            writer = path.name == 'environment-deployer-role.json'
            actions = [action.lower() for action in role['Actions']]
            exclusions = [action.lower() for action in role['NotActions']]
            for operation in operations:
                granted = (any(fnmatchcase(operation, action) for action in actions)
                           and not any(fnmatchcase(operation, exclusion) for exclusion in exclusions))
                if granted and not allowed_operation(operation, writer):
                    raise ValueError(f'{path.name}: Automation permission outside the deployment policy: {operation}')


if __name__ == '__main__':
    try:
        if len(sys.argv) < 3:
            raise ValueError('Usage: check-rbac-actions.py OPERATION_CATALOG_JSON ROLE_JSON [ROLE_JSON ...]')
        validate(json.loads(Path(sys.argv[1]).read_text()), [Path(path) for path in sys.argv[2:]])
        print('Automation role syntax, registered actions and effective permission policy passed.')
    except (ValueError, KeyError, OSError) as error:
        sys.exit(f'ERROR: {error}')
