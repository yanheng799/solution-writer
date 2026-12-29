"""FakeProvider 与解析 zip 构造工具（CI 不依赖真实 MinerU，issue #5）。"""
import io
import zipfile

from solution_writer.parser.base import ParsePollResult, ParseProgress, ProviderState

#: happy path 轮询序列：(ProviderState, MinerU 原始 state)
HAPPY_POLL_STATES = [
    (ProviderState.QUEUED, "waiting-file"),
    (ProviderState.QUEUED, "uploading"),
    (ProviderState.RUNNING, "running", ParseProgress(extracted_pages=3, total_pages=10)),
    (ProviderState.DONE, "done"),
]


def make_parsed_zip(*, md=None, middle=True,
                    images=(("images/a.jpg", b"\xff\xd8\xe0fakejpg"),),
                    extra_entries=()):
    """构造 MinerU 结果 zip 字节。md 默认 ~40 可见字符；middle=False 模拟 degraded。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("data/abc123/parsed/full.md",
                    md if md is not None else "# 标题\n\n" + "内容字符" * 10)
        if middle:
            zf.writestr("data/abc123/parsed/middle.json", '{"pdf_parse_version": "1.0"}')
        for name, data in images:
            zf.writestr(f"data/abc123/parsed/{name}", data)
        for name, data in extra_entries:
            zf.writestr(name, data)
    return buf.getvalue()


class FakeProvider:
    """测试替身：记录调用、按脚本返回轮询序列、download 解包预置 zip。"""

    def __init__(self, *, poll_states=None, zip_bytes=None, submit_error=None,
                 download_error=None, submit_gate=None):
        self._poll_states = poll_states or HAPPY_POLL_STATES
        self._zip_bytes = zip_bytes if zip_bytes is not None else make_parsed_zip()
        self._submit_error = submit_error
        self._download_error = download_error
        self._submit_gate = submit_gate
        self._seq = 0
        self._queues: dict[str, list] = {}
        self.submit_calls: list[str] = []          # filename 序列
        self.download_calls: list[str] = []        # zip_url 序列
        self.poll_snapshots: list = []             # 每次 poll 前 poll_hook() 的返回值
        self.poll_hook = None                      # 实例可覆盖（快照本地状态用）

    async def submit(self, file_path, filename, options):
        # 先记录再等 gate：锁测试需要观察"A 已进入 submit（挂 gate 中），B 未进入"
        self.submit_calls.append(filename)
        if self._submit_gate is not None:
            await self._submit_gate.wait()
        self._seq += 1
        task_id = f"fake-{self._seq}"
        if self._submit_error is not None:
            raise self._submit_error
        self._queues[task_id] = list(self._poll_states)
        return task_id

    async def poll(self, provider_task_id):
        if self.poll_hook is not None:
            self.poll_snapshots.append(self.poll_hook())
        # 未知 task_id 自动注册模板队列（恢复轮询场景：MinerU 侧任务已存在，
        # 编排用存量 batch_id 续查——M1-6 启动对账）
        queue = self._queues.setdefault(provider_task_id, list(self._poll_states))
        item = queue.pop(0) if queue else self._poll_states[-1]
        state, detail = item[0], item[1]
        progress = item[2] if len(item) > 2 else None   # 可选第三元素：ParseProgress
        if state is ProviderState.DONE:
            return ParsePollResult(state=state, progress=None, zip_url="http://fake/zip",
                                   error_code=None, error_message=None, detail_state=detail)
        if state is ProviderState.FAILED:
            return ParsePollResult(state=state, progress=None, zip_url=None,
                                   error_code="E999", error_message=detail,
                                   detail_state=detail)
        return ParsePollResult(state=state, progress=progress, zip_url=None,
                               error_code=None, error_message=None, detail_state=detail)

    async def download(self, zip_url, dest_dir):
        # 延迟导入：extract_parsed_zip 在任务 2（parser/mineru.py）落地
        from solution_writer.parser.mineru import extract_parsed_zip

        self.download_calls.append(str(zip_url))
        if self._download_error is not None:
            raise self._download_error
        dest_dir.mkdir(parents=True, exist_ok=True)
        tmp = dest_dir / "fake.zip"
        tmp.write_bytes(self._zip_bytes)
        try:
            extract_parsed_zip(tmp, dest_dir)  # 走真实落盘路径
        finally:
            tmp.unlink(missing_ok=True)
