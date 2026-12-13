-- 0003_platform_alias_unique.sql - M3：平台别名唯一约束。
--
-- 平台别名（alias）用于导入时的名称对照；若两个存活平台共用同一别名，
-- 导入映射会出现歧义。此处对存活行（deleted_at IS NULL）建立部分唯一
-- 索引，与 0001 的名称唯一索引同一套规则；空别名表示「未设置」，不参与
-- 唯一性。已随版本发布即冻结；后续结构变更一律新增迁移文件。

CREATE UNIQUE INDEX IF NOT EXISTS ux_platforms_alias
    ON platforms(alias) WHERE deleted_at IS NULL AND alias != '';
