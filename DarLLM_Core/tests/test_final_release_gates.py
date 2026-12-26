from pathlib import Path
from tempfile import TemporaryDirectory

from app.core.orchestrator import Orchestrator


def test_restart_persists_chat_and_automation(tmp_path):
    o = Orchestrator(tmp_path)
    cid = o.conversations.new_conversation()
    o.conversations.add_message('user', 'RELEASE_RESTART_MARKER', cid)
    job = o.automation.create('Release Job', 'noop', 60, True)
    o.shutdown()
    restored = Orchestrator(tmp_path)
    assert restored.conversations.current_id() == cid
    assert restored.conversations.history(cid)[0]['content'] == 'RELEASE_RESTART_MARKER'
    assert restored.automation.get(job['id'])['enabled'] is True
    restored.shutdown()


def test_fresh_data_root_has_no_source_state(tmp_path):
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        o = Orchestrator(root)
        assert (root / 'data' / 'workspace').is_dir()
        assert not (root / 'conversations.json').exists()
        assert not (root / 'memory.json').exists()
        assert not list(root.glob('*.log'))
        o.shutdown()
