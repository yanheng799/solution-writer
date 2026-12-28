"""FastAPI 应用占位。

后端 API 设计（资源形状、SSE 事件协议）待详细设计阶段确定。
当前仅提供健康检查端点，验证 FastAPI + AgentScope 依赖可正常加载。
"""

from fastapi import FastAPI

from solution_writer import __version__

app = FastAPI(
    title="solution-writer",
    description="AgentScope 驱动的技术方案写作智能体",
    version=__version__,
)


@app.get("/health")
def health() -> dict:
    """健康检查."""
    return {"status": "ok", "version": __version__}


def main() -> None:
    """本地启动入口：uv run solution-writer."""
    import uvicorn

    uvicorn.run(
        "solution_writer.main:app",
        host="127.0.0.1",
        port=8000,
        reload=True,
    )


if __name__ == "__main__":
    main()
