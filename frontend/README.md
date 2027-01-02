# solution-writer frontend

M3 前端：React 18 + Vite + TypeScript + Ant Design 5，按 [docs/m3-design.md](../docs/m3-design.md) §7 实现。

当前状态：**UI 设计基线**。界面与交互全量落地（五阶段面板、章节六态、参数冲突组、图片替换、全文预览、导出），
数据层默认走内置 mock（`src/api/mock.ts`），可在不启动后端的情况下完整验收每一个界面状态。

## 启动

```bash
npm install
npm run dev        # http://localhost:5173
npm run build      # tsc --noEmit + vite build → frontend/dist（生产由 FastAPI 静态挂载）
```

## 接真实后端

```bash
# 默认 mock；接后端时关掉 mock（dev 已配置 /api → http://localhost:8000 代理）
VITE_USE_MOCK=false npm run dev
```

`src/api/mock.ts` 与 `src/api/client.ts` 同签名，出口在 `src/api/index.ts`：
UI 代码只依赖 `api`，切换后端不改任何组件。

## 目录

```
src/
├── main.tsx  App.tsx  theme.ts  types.ts   # 入口 / 路由 / AntD 主题 / 契约类型
├── api/       index.ts（出口）· mock.ts（设计基线数据）· client.ts（真实端点）· error.ts
├── hooks/     useWorkspace.ts（面板数据 + SSE 事件分发）· useProjectEvents.ts
├── pages/     ProjectList.tsx（#/）· Workspace.tsx（#/projects/:pid）
├── panels/    FilesPanel · ParamsPanel · OutlinePanel · ChaptersNav · ExportBar（左栏阶段面板）
├── components/ ChapterCard · ParamTable · OutlineView · FullDocView · MaterialsView
│              ImageReplaceModal · ExperienceDrawer · MarkdownView · StatusChip
└── styles/app.css                         # 视觉系统（tokens / 版式 / 组件样式）
```

## 视觉基调

「工程图纸 / 技术档案」：纸感底色 + 28px 细线网格 + 纸纹颗粒；正文宋体、标注与数字等宽；
唯一高饱和色朱红 `#bf3a25` 只用于主操作、当前阶段与 stale 警示；状态色均为低饱和墨调小面积点/徽标。
所有颜色、字体、间距在 `styles/app.css` 的 `:root` 与 `theme.ts` 中统一定义。

## 与设计文档的对应

- §7.2 布局：左栏 360px 可折叠（阶段徽标 / 阶段索引 / 阶段面板 / 章节导航 / 导出条 / 经验抽屉入口），右栏文档流（资料 / 参数 / 大纲 / 章节 / 全文 五个视图切换）。
- §7.3 阶段面板：materials 上传三分区 + parse_status 徽标 + 失败原因 + reparse / 删除；params_pending 计数 / 冲突组 / 截断 + 一键全采纳 + 确认清单（0 参数二次确认 ack_empty）；outline_pending 生成 / 版本 / 确认（409 outline_conflict 就地展示）；writing 章节导航 + 在途提示 + 全部标为已复核；completed 导出主操作 + 回落提示。
- §7.4 右栏：参数表格冲突组高亮与组标签、行内编辑、采纳 / 拒绝 / 反悔；大纲渲染态 ⇄ 编辑态；章节卡片六态与评审专题、stale 原因横幅；图片点击进替换弹窗；全文预览与 409 文案。
- §7.5 SSE：`connected` 全量快照重取，`chapter.delta` 按 chapter_id 累积，`awaiting_confirm` / `failed` 到达后丢弃缓冲并重取详情，`image.updated` 重取图片与章节。

## 尚未包含（后续切片）

- Vitest + Testing Library 组件/hook 测试（B9）；
- 与真实后端的联调回归（本基线只保证 mock 与契约类型一致）；
- 生产构建挂载进 `main.py`（属后端切片）。
