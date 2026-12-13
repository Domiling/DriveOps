-- 0004_order_rebate_fee.sql - M3：订单返利与单笔抽成分列。
--
-- 历史系统中「返利 / 补贴」与「单笔平台抽成」只能写进备注文本，无法参与
-- 统计与对账。此处为订单追加两个可空的整数最小货币单位列：
-- - rebate_minor：返利 / 补贴金额；
-- - platform_fee_minor：单笔平台抽成金额（区别于平台的百分比抽成率）。
-- 两列均可空（历史数据按 NULL 保留），只允许非负值。已随版本发布即冻结；
-- 后续结构变更一律新增迁移文件。

ALTER TABLE orders ADD COLUMN rebate_minor INTEGER
    CHECK (rebate_minor IS NULL OR rebate_minor >= 0);
ALTER TABLE orders ADD COLUMN platform_fee_minor INTEGER
    CHECK (platform_fee_minor IS NULL OR platform_fee_minor >= 0);
