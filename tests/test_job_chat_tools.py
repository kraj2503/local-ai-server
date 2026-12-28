from app.agents.agent import TOOL_ACTION_NAMES
from app.job_assistant.chat_tools import JOB_TOOL_NAMES, _download_links, build_job_tools


def test_tool_names_are_registered_with_agent():
    tools = build_job_tools(session=None, session_factory=None)
    assert {tool.name for tool in tools} == JOB_TOOL_NAMES
    assert JOB_TOOL_NAMES <= TOOL_ACTION_NAMES


def test_download_links_include_docx_only_when_present():
    assert "docx" not in _download_links("abc", False)
    assert "format=docx" in _download_links("abc", True)
    assert "/pwa/jobs/resume-manager/resumes/abc/download?format=pdf" in _download_links("abc", True)
