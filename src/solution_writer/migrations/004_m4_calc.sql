-- 004_m4_calc.sql — M4-1 签核链（D41）：计算项签核人与时间

-- calc_items 增 confirmed_by / confirmed_at：签核逐项留痕，重算即作废置空
ALTER TABLE calc_items ADD COLUMN confirmed_by TEXT;
ALTER TABLE calc_items ADD COLUMN confirmed_at TEXT;
