import json
from threading import get_ident
from zipfile import ZipFile

from openjarvis.core.types import ToolCall, ToolResult
from openjarvis.tools._stubs import BaseTool, ToolExecutor, ToolSpec
from openjarvis.tools.workspace_files import WorkspaceFilesTool


def test_duplicate_report_and_archive_preserve_originals(tmp_path):
    source, destination = tmp_path / "source", tmp_path / "archives"
    source.mkdir()
    destination.mkdir()
    for name in ("one.txt", "two.txt"):
        (source / name).write_text("문서", encoding="utf8")
    tool = WorkspaceFilesTool(allowed_dirs=[str(tmp_path)])
    duplicates = tool.execute(action="duplicates", directory=str(source))
    assert json.loads(duplicates.content) == [["one.txt", "two.txt"]]
    backup = tool.execute(
        action="backup", directory=str(source), destination=str(destination)
    )
    assert backup.success
    with ZipFile(backup.content) as archive:
        assert archive.read("one.txt").decode("utf8") == "문서"
        assert set(archive.namelist()) == {"one.txt", "two.txt"}
    assert not tool.execute(
        action="backup", directory=str(source), destination=str(source)
    ).success
    assert not tool.execute(action="list", directory=str(tmp_path.parent)).success


def test_browser_tool_calls_keep_the_same_thread_across_executors():
    class ThreadProbe(BaseTool):
        @property
        def spec(self):
            return ToolSpec(name="probe", description="", category="browser")

        def execute(self, **params):
            return ToolResult(tool_name="probe", content=str(get_ident()), success=True)

    ids = set()
    for _ in range(4):
        executor = ToolExecutor([ThreadProbe()])
        result = executor.execute(ToolCall(id="probe", name="probe", arguments="{}"))
        assert result.success
        ids.add(result.content)
    assert len(ids) == 1
