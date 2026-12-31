from pathlib import Path
from importlib.resources import files
from app.core_service.server import CoreAPI

def test_installed_layout_initializes_prompt_without_source_tree(tmp_path):
    api=object.__new__(CoreAPI)
    api.project_root=tmp_path/'installed'
    api.data_dir=tmp_path/'profile'
    api._ensure_data_layout()
    prompt=api.data_dir/'data/prompts/base_prompt.md'
    assert prompt.read_text(encoding='utf-8')==files('app.resources').joinpath('base_prompt.md').read_text(encoding='utf-8')
    prompt.write_text('user customization',encoding='utf-8')
    api._ensure_data_layout()
    assert prompt.read_text(encoding='utf-8')=='user customization'

def test_packaged_template_matches_source_template():
    root=Path(__file__).resolve().parents[1]
    assert (root/'data/prompts/base_prompt.md').read_text(encoding='utf-8')==files('app.resources').joinpath('base_prompt.md').read_text(encoding='utf-8')

def test_default_profile_constructor_initializes_packaged_prompt(tmp_path,monkeypatch):
    monkeypatch.setenv('APPDATA',str(tmp_path/'roaming'))
    monkeypatch.setenv('LOCALAPPDATA',str(tmp_path/'local'))
    monkeypatch.delenv('DARLLM_DATA_DIR',raising=False)
    root=tmp_path/'installed'
    root.mkdir()
    api=CoreAPI(root)
    assert (api.data_dir/'data/prompts/base_prompt.md').read_text(encoding='utf-8')==files('app.resources').joinpath('base_prompt.md').read_text(encoding='utf-8')


def test_both_copies_of_the_base_prompt_are_the_same():
    """The one in data/ wins when it is there, so a change to the other alone would do nothing."""
    core = Path(__file__).resolve().parents[1]
    first, second = (core / place / "base_prompt.md" for place in ("app/resources", "data/prompts"))
    assert first.read_text(encoding="utf-8") == second.read_text(encoding="utf-8")
