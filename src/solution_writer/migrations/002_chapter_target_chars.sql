-- 002_chapter_target_chars.sql — 章节级用户目标字数（2027-01-01 裁决：每章可给大概字数）
-- 解析优先级：chapters.target_chars > SOLUTION_WRITER_CHAPTER_TARGET_CHARS > 模板中位数 > 2000
-- 入口：POST …/chapters/{cid}/generate 可选 target_chars（切片 5 接端点）

ALTER TABLE chapters ADD COLUMN target_chars INTEGER
    CHECK (target_chars IS NULL OR target_chars > 0);