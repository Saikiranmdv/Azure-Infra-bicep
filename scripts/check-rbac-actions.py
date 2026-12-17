#!/usr/bin/env python3
"""Reject unsupported Automation role actions against Azure's operation catalog.

An ARM resource type's read/write action is not necessarily a registered custom-role
action. Check explicit actions and wildcard patterns before changing any roles.
"""
from fnmatch import fnmatchcase
import json
from pathlib import Path
import sys


def validate(catalog, role_paths):
    if not isinstance(catalog, list) or not catalog or not all(isinstance(action, str) for action in catalog):
        raise ValueError('The Azure Automation operation catalog must be a nonempty array of action names.')
    operations = [action.lower() for action in catalog]
    for path in role_paths:
        role = json.loads(path.read_text())
        for field in ('Actions', 'NotActions'):
            for action in role[field]:
                if action.lower().startswith('microsoft.automation/'):
                    if not any(fnmatchcase(operation, action.lower()) for operation in operations):
                        raise ValueError(f'{path.name}: unsupported Automation {field} entry: {action}')


if __name__ == '__main__':
    try:
        if len(sys.argv) < 3:
            raise ValueError('Usage: check-rbac-actions.py OPERATION_CATALOG_JSON ROLE_JSON [ROLE_JSON ...]')
        validate(json.loads(Path(sys.argv[1]).read_text()), [Path(path) for path in sys.argv[2:]])
        print('Automation role actions match the registered Azure provider catalog.')
    except (ValueError, KeyError, OSError) as error:
        sys.exit(f'ERROR: {error}')
