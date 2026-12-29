"""ParserProvider 抽象测试（docs/m1-design.md §10.6）。"""
from solution_writer.parser.base import (
    ParseOptions, ParsePollResult, ParseProgress, ParserProvider, ProviderState,
)


def test_provider_state_values():
    assert ProviderState.QUEUED == "queued"
    assert ProviderState.RUNNING == "running"
    assert ProviderState.DONE == "done"
    assert ProviderState.FAILED == "failed"


def test_parse_poll_result_fields():
    r = ParsePollResult(
        state=ProviderState.RUNNING, progress=ParseProgress(extracted_pages=3, total_pages=10),
        zip_url=None, error_code=None, error_message=None, detail_state="running",
    )
    assert r.progress.extracted_pages == 3
    assert r.zip_url is None


def test_protocol_methods():
    assert hasattr(ParserProvider, "submit")
    assert hasattr(ParserProvider, "poll")
    assert hasattr(ParserProvider, "download")
