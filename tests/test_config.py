"""config 测试：默认值、SOLUTION_WRITER_ 前缀、无前缀密钥别名。"""

from pathlib import Path

from solution_writer.config import Settings


def test_defaults():
    s = Settings(_env_file=None)
    assert s.data_dir == Path("./data")
    assert s.mineru_base_url == "https://mineru.net/api/v4"
    assert s.max_poll_seconds == 1800
    assert s.fts_tokenizer == "trigram"
    assert s.mineru_api_token == ""
    # M2-4（docs/m2-design.md §15）
    assert s.context_summary_budget == 3600
    assert s.summary_max_tokens == 512
    assert s.chapter_target_chars is None     # 空=模板中位数自适应
    # M2-5（docs/m2-design.md §15）
    assert s.chapter_max_tokens == 4096
    assert s.max_rewrites == 2
    assert s.max_continuations == 2


def test_prefixed_env_override(monkeypatch):
    monkeypatch.setenv("SOLUTION_WRITER_DATA_DIR", "D:/custom-data")
    monkeypatch.setenv("SOLUTION_WRITER_MAX_POLL_SECONDS", "600")
    s = Settings(_env_file=None)
    assert s.data_dir == Path("D:/custom-data")
    assert s.max_poll_seconds == 600


def test_unprefixed_token_aliases(monkeypatch):
    monkeypatch.setenv("MINERU_API_TOKEN", "tok-123")
    monkeypatch.setenv("DASHSCOPE_API_KEY", "sk-456")
    s = Settings(_env_file=None)
    assert s.mineru_api_token == "tok-123"
    assert s.dashscope_api_key == "sk-456"
