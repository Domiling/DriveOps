-- 0005_token_scope.sql - M3：API 令牌读写范围。
--
-- 此前所有令牌一律等同管理员（可读可写），最小权限无法落地。此处为令牌
-- 追加 scope 列（'read' = 仅读，'write' = 可读可写）。存量行按 'write'
-- 兼容升级（旧令牌行为不变）；新令牌由创建方显式选择。已随版本发布即
-- 冻结；后续结构变更一律新增迁移文件。

ALTER TABLE api_tokens ADD COLUMN scope TEXT NOT NULL DEFAULT 'write'
    CHECK (scope IN ('read', 'write'));
