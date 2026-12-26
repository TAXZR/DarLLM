from pathlib import Path
import tempfile

import pytest

from app.core_service.server import CoreAPI, CoreAPIRequestError


def test_release_api_boundaries():
    api = CoreAPI(Path.cwd(), data_dir=Path(tempfile.mkdtemp()))
    cases = [
        {"method": "automation_create", "params": {"name": "x", "prompt": "p", "interval_seconds": True}},
        {"method": "automation_create", "params": {"name": "", "prompt": "p", "interval_seconds": 60}},
        {"method": "automation_create", "params": {"name": "x", "prompt": "p", "interval_seconds": 59}},
        {"method": "automation_set_enabled", "params": {"automation_id": "x" * 65, "enabled": True}},
        {"method": "search_files", "params": {"query": "x" * 4097}},
    ]
    for payload in cases:
        with pytest.raises((CoreAPIRequestError, ValueError, KeyError, PermissionError)):
            api.dispatch(payload)
