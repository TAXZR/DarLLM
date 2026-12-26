"""A file named without its folder is looked for in the workspace."""
import pytest

from app.core.path_policy import PathPolicy
from app.skills.builtin import file_info, file_ingest


def test_a_file_is_added_by_its_name(tmp_path):
    policy = PathPolicy(tmp_path)
    (policy.workspace / "sub").mkdir(parents=True)
    (policy.workspace / "note.txt").write_text("hello")
    (policy.workspace / "sub" / "other.txt").write_text("hi")
    context = {"base_dir": str(tmp_path), "data_dir": str(tmp_path)}
    added = file_ingest.run(context, {"path": "note.txt"})
    assert added["source"] == str(policy.workspace / "note.txt")
    assert file_info.run(context, {"path": "sub/other.txt"})["size_bytes"] == 2
    assert policy.resolve_search_root("sub") == policy.workspace / "sub"


@pytest.mark.parametrize("path", ["../secret.txt", "sub/../../../secret.txt", "~/secret.txt", "/etc/passwd", "//server/share/a", "\\\\server\\share\\a"])
def test_a_name_cannot_leave_the_workspace(tmp_path, path):
    with pytest.raises(PermissionError):
        PathPolicy(tmp_path).resolve_managed(path)
