-- MySQL Community Server 8.0.44
-- Initial install and repeat runs; existing tables are not migrated.
CREATE DATABASE IF NOT EXISTS garden_maintenance CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
USE garden_maintenance;
SET NAMES utf8mb4 COLLATE utf8mb4_0900_ai_ci;
SET SESSION time_zone = '+00:00';
SET SESSION TRANSACTION ISOLATION LEVEL REPEATABLE READ;

-- R8 养护单位
CREATE TABLE IF NOT EXISTS `maintenance_unit` (
    `maintenance_unit_id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '养护单位编号',
    `unit_name` VARCHAR(120) NOT NULL COMMENT '单位名称',
    PRIMARY KEY (`maintenance_unit_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='养护单位';

-- R1 绿地
CREATE TABLE IF NOT EXISTS `green_space` (
    `green_space_id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '绿地编号',
    `name` VARCHAR(120) NOT NULL COMMENT '绿地名称',
    `space_type` VARCHAR(24) NOT NULL COMMENT '绿地类型',
    `area_m2` DECIMAL(12,2) NOT NULL COMMENT '绿地面积（㎡）',
    `district_name` VARCHAR(64) NOT NULL COMMENT '行政区名称',
    `maintenance_grade` VARCHAR(24) NOT NULL COMMENT '养护等级',
    `center_longitude` DECIMAL(9,6) NOT NULL COMMENT '中心点经度',
    `center_latitude` DECIMAL(8,6) NOT NULL COMMENT '中心点纬度',
    `established_year` SMALLINT UNSIGNED NOT NULL COMMENT '建成年份',
    `boundary_data` JSON NULL DEFAULT NULL COMMENT '绿地边界对象',
    `maintenance_unit_id` BIGINT UNSIGNED NOT NULL COMMENT '养护单位编号',
    PRIMARY KEY (`green_space_id`),
    CONSTRAINT fk_r1_1 FOREIGN KEY (`maintenance_unit_id`) REFERENCES `maintenance_unit` (`maintenance_unit_id`) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT ck_r1_1 CHECK (`space_type` IN ('PARK', 'PROTECTIVE', 'ATTACHED', 'PRODUCTION')),
    CONSTRAINT ck_r1_2 CHECK (`maintenance_grade` IN ('SPECIAL', 'FIRST', 'SECOND')),
    CONSTRAINT ck_r1_3 CHECK (area_m2 > 0),
    CONSTRAINT ck_r1_4 CHECK (center_longitude BETWEEN -180 AND 180),
    CONSTRAINT ck_r1_5 CHECK (center_latitude BETWEEN -90 AND 90)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='绿地';

-- R2 古树名木
CREATE TABLE IF NOT EXISTS `ancient_tree` (
    `ancient_tree_id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '古树名木编号',
    `species_name` VARCHAR(120) NOT NULL COMMENT '树种或植物名称',
    `tree_age_years` SMALLINT UNSIGNED NOT NULL COMMENT '树龄（年）',
    `protection_grade` VARCHAR(24) NOT NULL COMMENT '保护等级',
    `growth_status` VARCHAR(24) NOT NULL COMMENT '生长状态',
    `green_space_id` BIGINT UNSIGNED NULL DEFAULT NULL COMMENT '绿地编号',
    `location_description` VARCHAR(500) NOT NULL COMMENT '位置描述',
    `ownership_unit_name` VARCHAR(120) NOT NULL COMMENT '权属单位',
    `recognized_date` DATE NOT NULL COMMENT '认定日期',
    PRIMARY KEY (`ancient_tree_id`),
    CONSTRAINT fk_r2_1 FOREIGN KEY (`green_space_id`) REFERENCES `green_space` (`green_space_id`) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT ck_r2_1 CHECK (`protection_grade` IN ('FIRST', 'SECOND', 'THIRD', 'FAMOUS')),
    CONSTRAINT ck_r2_2 CHECK (`growth_status` IN ('GOOD', 'FAIR', 'WEAK', 'ENDANGERED'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='古树名木';

-- R9 植物种类
CREATE TABLE IF NOT EXISTS `plant_species` (
    `plant_species_id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '植物种类编号',
    `species_name` VARCHAR(120) NOT NULL COMMENT '树种或植物名称',
    PRIMARY KEY (`plant_species_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='植物种类';

-- R3 植物配置
CREATE TABLE IF NOT EXISTS `planting_configuration` (
    `planting_configuration_id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '植物配置编号',
    `green_space_id` BIGINT UNSIGNED NOT NULL COMMENT '绿地编号',
    `plant_species_id` BIGINT UNSIGNED NOT NULL COMMENT '植物种类编号',
    `planted_quantity` INT UNSIGNED NOT NULL COMMENT '种植数量',
    `planted_area_m2` DECIMAL(12,2) NOT NULL COMMENT '种植面积（㎡）',
    `planted_at` DATETIME(3) NOT NULL COMMENT '种植时间',
    `growth_status` VARCHAR(24) NOT NULL COMMENT '生长状态',
    `updated_at` DATETIME(3) NOT NULL COMMENT '最后更新时间',
    PRIMARY KEY (`planting_configuration_id`),
    CONSTRAINT uq_r3_1 UNIQUE (`green_space_id`, `plant_species_id`),
    CONSTRAINT fk_r3_1 FOREIGN KEY (`green_space_id`) REFERENCES `green_space` (`green_space_id`) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT fk_r3_2 FOREIGN KEY (`plant_species_id`) REFERENCES `plant_species` (`plant_species_id`) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT ck_r3_1 CHECK (`growth_status` IN ('SEEDLING', 'MATURE', 'AGING')),
    CONSTRAINT ck_r3_2 CHECK (planted_area_m2 >= 0),
    CONSTRAINT ck_r3_3 CHECK (updated_at >= planted_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='植物配置';

-- R10 养护班组
CREATE TABLE IF NOT EXISTS `maintenance_team` (
    `maintenance_team_id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '养护班组编号',
    `team_name` VARCHAR(120) NOT NULL COMMENT '班组名称',
    PRIMARY KEY (`maintenance_team_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='养护班组';

-- R4 养护计划
CREATE TABLE IF NOT EXISTS `maintenance_plan` (
    `maintenance_plan_id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '养护计划编号',
    `green_space_id` BIGINT UNSIGNED NOT NULL COMMENT '绿地编号',
    `work_type` VARCHAR(24) NOT NULL COMMENT '养护作业类型',
    `cycle_type` VARCHAR(24) NOT NULL COMMENT '养护周期',
    `planned_hours` DECIMAL(10,2) NOT NULL COMMENT '计划工时',
    `maintenance_team_id` BIGINT UNSIGNED NOT NULL COMMENT '养护班组编号',
    `is_active` TINYINT UNSIGNED NOT NULL DEFAULT 1 COMMENT '计划是否生效',
    PRIMARY KEY (`maintenance_plan_id`),
    CONSTRAINT fk_r4_1 FOREIGN KEY (`green_space_id`) REFERENCES `green_space` (`green_space_id`) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT fk_r4_2 FOREIGN KEY (`maintenance_team_id`) REFERENCES `maintenance_team` (`maintenance_team_id`) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT ck_r4_1 CHECK (`cycle_type` IN ('WEEK', 'MONTH', 'QUARTER')),
    CONSTRAINT ck_r4_2 CHECK (`work_type` IN ('PRUNE', 'WEED', 'FERTILIZE', 'REPLANT', 'CLEAN', 'COLD_PROTECTION')),
    CONSTRAINT ck_r4_3 CHECK (planned_hours >= 0),
    CONSTRAINT ck_r4_4 CHECK (is_active IN (0, 1))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='养护计划';

-- R30 系统账号
CREATE TABLE IF NOT EXISTS `user_account` (
    `user_account_id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '系统账号编号',
    `username` VARCHAR(64) NOT NULL COMMENT '登录名',
    `password_hash` VARCHAR(255) NOT NULL COMMENT '密码哈希',
    `is_enabled` TINYINT UNSIGNED NOT NULL DEFAULT 1 COMMENT '是否启用',
    `failed_login_count` SMALLINT UNSIGNED NOT NULL DEFAULT 0 COMMENT '连续登录失败次数',
    `lock_expires_at` DATETIME(3) NULL DEFAULT NULL COMMENT '登录锁定截止时间',
    PRIMARY KEY (`user_account_id`),
    CONSTRAINT uq_r30_1 UNIQUE (`username`),
    CONSTRAINT ck_r30_1 CHECK (is_enabled IN (0, 1))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='系统账号';

-- R5 养护工单
CREATE TABLE IF NOT EXISTS `work_order` (
    `work_order_id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '养护工单编号',
    `green_space_id` BIGINT UNSIGNED NOT NULL COMMENT '绿地编号',
    `maintenance_team_id` BIGINT UNSIGNED NOT NULL COMMENT '养护班组编号',
    `parent_work_order_id` BIGINT UNSIGNED NULL DEFAULT NULL COMMENT '原工单编号',
    `work_type` VARCHAR(24) NOT NULL COMMENT '养护作业类型',
    `dispatched_at` DATETIME(3) NULL DEFAULT NULL COMMENT '派单时间',
    `due_at` DATETIME(3) NOT NULL COMMENT '要求完成时间',
    `completed_at` DATETIME(3) NULL DEFAULT NULL COMMENT '实际完工时间',
    `order_status` VARCHAR(24) NOT NULL DEFAULT 'PENDING_DISPATCH' COMMENT '工单状态',
    `acceptor_user_account_id` BIGINT UNSIGNED NULL DEFAULT NULL COMMENT '验收账号编号',
    `acceptance_at` DATETIME(3) NULL DEFAULT NULL COMMENT '验收时间',
    `acceptance_result` VARCHAR(24) NULL DEFAULT NULL COMMENT '验收结论',
    PRIMARY KEY (`work_order_id`),
    CONSTRAINT fk_r5_1 FOREIGN KEY (`green_space_id`) REFERENCES `green_space` (`green_space_id`) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT fk_r5_2 FOREIGN KEY (`maintenance_team_id`) REFERENCES `maintenance_team` (`maintenance_team_id`) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT fk_r5_3 FOREIGN KEY (`parent_work_order_id`) REFERENCES `work_order` (`work_order_id`) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT fk_r5_4 FOREIGN KEY (`acceptor_user_account_id`) REFERENCES `user_account` (`user_account_id`) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT ck_r5_1 CHECK (`order_status` IN ('PENDING_DISPATCH', 'DISPATCHED', 'IN_PROGRESS', 'COMPLETED', 'ACCEPTED', 'VOID')),
    CONSTRAINT ck_r5_2 CHECK (`acceptance_result` IN ('PASS', 'FAIL')),
    CONSTRAINT ck_r5_3 CHECK (`work_type` IN ('PRUNE', 'WEED', 'FERTILIZE', 'REPLANT', 'CLEAN', 'COLD_PROTECTION')),
    CONSTRAINT ck_r5_4 CHECK (dispatched_at IS NULL OR due_at >= dispatched_at),
    CONSTRAINT ck_r5_5 CHECK (completed_at IS NULL OR dispatched_at IS NULL OR completed_at >= dispatched_at),
    CONSTRAINT ck_r5_6 CHECK (acceptance_at IS NULL OR (completed_at IS NOT NULL AND acceptance_at >= completed_at))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='养护工单';

-- R6 作业记录
CREATE TABLE IF NOT EXISTS `work_log` (
    `work_log_id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '作业记录编号',
    `work_order_id` BIGINT UNSIGNED NOT NULL COMMENT '养护工单编号',
    `worker_user_account_id` BIGINT UNSIGNED NOT NULL COMMENT '作业账号编号',
    `started_at` DATETIME(3) NOT NULL COMMENT '开始时间',
    `ended_at` DATETIME(3) NOT NULL COMMENT '结束时间',
    `work_description` TEXT NOT NULL COMMENT '作业内容',
    `labor_hours` DECIMAL(10,2) NOT NULL COMMENT '投入工时',
    `photo_path` VARCHAR(500) NULL DEFAULT NULL COMMENT '照片存储路径',
    `weather_condition` VARCHAR(80) NULL DEFAULT NULL COMMENT '天气条件',
    PRIMARY KEY (`work_log_id`),
    CONSTRAINT fk_r6_1 FOREIGN KEY (`work_order_id`) REFERENCES `work_order` (`work_order_id`) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT fk_r6_2 FOREIGN KEY (`worker_user_account_id`) REFERENCES `user_account` (`user_account_id`) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT ck_r6_1 CHECK (ended_at >= started_at),
    CONSTRAINT ck_r6_2 CHECK (labor_hours >= 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='作业记录';

-- R12 物料
CREATE TABLE IF NOT EXISTS `material` (
    `material_id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '物料编号',
    `material_name` VARCHAR(120) NOT NULL COMMENT '物料名称',
    `stock_unit` VARCHAR(16) NOT NULL COMMENT '库存计量单位',
    `stock_quantity` DECIMAL(12,4) NOT NULL DEFAULT 0 COMMENT '库存余额',
    PRIMARY KEY (`material_id`),
    CONSTRAINT ck_r12_1 CHECK (stock_quantity >= 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='物料';

-- R7 物料消耗明细
CREATE TABLE IF NOT EXISTS `material_usage` (
    `material_usage_id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '物料消耗明细编号',
    `work_log_id` BIGINT UNSIGNED NOT NULL COMMENT '作业记录编号',
    `material_id` BIGINT UNSIGNED NOT NULL COMMENT '物料编号',
    `issued_quantity` DECIMAL(12,4) NOT NULL COMMENT '领用数量',
    `unit_price` DECIMAL(12,4) NOT NULL COMMENT '领用单价',
    PRIMARY KEY (`material_usage_id`),
    CONSTRAINT fk_r7_1 FOREIGN KEY (`work_log_id`) REFERENCES `work_log` (`work_log_id`) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT fk_r7_2 FOREIGN KEY (`material_id`) REFERENCES `material` (`material_id`) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT ck_r7_1 CHECK (issued_quantity > 0),
    CONSTRAINT ck_r7_2 CHECK (unit_price >= 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='物料消耗明细';

-- R11 复壮实施记录
CREATE TABLE IF NOT EXISTS `tree_rejuvenation` (
    `tree_rejuvenation_id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '复壮实施记录编号',
    `ancient_tree_id` BIGINT UNSIGNED NOT NULL COMMENT '古树名木编号',
    `treatment_plan` TEXT NOT NULL COMMENT '复壮方案',
    `implementation_details` TEXT NOT NULL COMMENT '实施内容',
    `implemented_at` DATETIME(3) NOT NULL COMMENT '复壮实施时间',
    `review_status` VARCHAR(24) NOT NULL DEFAULT 'PENDING' COMMENT '审核状态',
    PRIMARY KEY (`tree_rejuvenation_id`),
    CONSTRAINT fk_r11_1 FOREIGN KEY (`ancient_tree_id`) REFERENCES `ancient_tree` (`ancient_tree_id`) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT ck_r11_1 CHECK (`review_status` IN ('PENDING', 'APPROVED', 'REJECTED'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='复壮实施记录';

-- R15 病虫害种类
CREATE TABLE IF NOT EXISTS `pest_species` (
    `pest_species_id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '病虫害种类编号',
    `chinese_name` VARCHAR(120) NOT NULL COMMENT '中文名称',
    `latin_name` VARCHAR(120) NULL DEFAULT NULL COMMENT '拉丁学名',
    `occurrence_pattern` TEXT NOT NULL COMMENT '发生规律',
    `danger_grade` VARCHAR(24) NOT NULL COMMENT '危害等级',
    PRIMARY KEY (`pest_species_id`),
    CONSTRAINT ck_r15_1 CHECK (`danger_grade` IN ('LIGHT', 'MEDIUM', 'HEAVY'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='病虫害种类';

-- R13 病虫害寄主关系
CREATE TABLE IF NOT EXISTS `pest_host` (
    `pest_species_id` BIGINT UNSIGNED NOT NULL COMMENT '病虫害种类编号',
    `plant_species_id` BIGINT UNSIGNED NOT NULL COMMENT '植物种类编号',
    PRIMARY KEY (`pest_species_id`, `plant_species_id`),
    CONSTRAINT fk_r13_1 FOREIGN KEY (`pest_species_id`) REFERENCES `pest_species` (`pest_species_id`) ON DELETE CASCADE ON UPDATE RESTRICT,
    CONSTRAINT fk_r13_2 FOREIGN KEY (`plant_species_id`) REFERENCES `plant_species` (`plant_species_id`) ON DELETE CASCADE ON UPDATE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='病虫害寄主关系';

-- R14 工单来源计划
CREATE TABLE IF NOT EXISTS `work_order_plan` (
    `work_order_id` BIGINT UNSIGNED NOT NULL COMMENT '养护工单编号',
    `maintenance_plan_id` BIGINT UNSIGNED NOT NULL COMMENT '养护计划编号',
    PRIMARY KEY (`work_order_id`),
    CONSTRAINT fk_r14_1 FOREIGN KEY (`work_order_id`) REFERENCES `work_order` (`work_order_id`) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT fk_r14_2 FOREIGN KEY (`maintenance_plan_id`) REFERENCES `maintenance_plan` (`maintenance_plan_id`) ON DELETE RESTRICT ON UPDATE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='工单来源计划';

-- R16 监测记录
CREATE TABLE IF NOT EXISTS `pest_monitoring` (
    `pest_monitoring_id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '监测记录编号',
    `green_space_id` BIGINT UNSIGNED NOT NULL COMMENT '绿地编号',
    `plant_species_id` BIGINT UNSIGNED NOT NULL COMMENT '植物种类编号',
    `pest_species_id` BIGINT UNSIGNED NOT NULL COMMENT '病虫害种类编号',
    `affected_area_m2` DECIMAL(12,2) NULL DEFAULT NULL COMMENT '发生面积（㎡）',
    `affected_plant_count` INT UNSIGNED NULL DEFAULT NULL COMMENT '受害株数',
    `severity` VARCHAR(24) NOT NULL COMMENT '危害程度',
    `observed_at` DATETIME(3) NOT NULL COMMENT '监测时间',
    `observer_user_account_id` BIGINT UNSIGNED NOT NULL COMMENT '监测账号编号',
    `image_path` VARCHAR(500) NULL DEFAULT NULL COMMENT '影像存储路径',
    `review_status` VARCHAR(24) NOT NULL DEFAULT 'PENDING' COMMENT '审核状态',
    `reviewer_user_account_id` BIGINT UNSIGNED NULL DEFAULT NULL COMMENT '审核账号编号',
    `reviewed_at` DATETIME(3) NULL DEFAULT NULL COMMENT '审核时间',
    PRIMARY KEY (`pest_monitoring_id`),
    CONSTRAINT fk_r16_1 FOREIGN KEY (`green_space_id`) REFERENCES `green_space` (`green_space_id`) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT fk_r16_2 FOREIGN KEY (`plant_species_id`) REFERENCES `plant_species` (`plant_species_id`) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT fk_r16_3 FOREIGN KEY (`pest_species_id`) REFERENCES `pest_species` (`pest_species_id`) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT fk_r16_4 FOREIGN KEY (`observer_user_account_id`) REFERENCES `user_account` (`user_account_id`) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT fk_r16_5 FOREIGN KEY (`reviewer_user_account_id`) REFERENCES `user_account` (`user_account_id`) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT ck_r16_1 CHECK (`severity` IN ('LIGHT', 'MEDIUM', 'HEAVY')),
    CONSTRAINT ck_r16_2 CHECK (`review_status` IN ('PENDING', 'APPROVED', 'REJECTED')),
    CONSTRAINT ck_r16_3 CHECK (affected_area_m2 IS NOT NULL OR affected_plant_count IS NOT NULL),
    CONSTRAINT ck_r16_4 CHECK (affected_area_m2 IS NULL OR affected_area_m2 >= 0),
    CONSTRAINT ck_r16_5 CHECK (reviewed_at IS NULL OR reviewed_at >= observed_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='监测记录';

-- R17 预警规则
CREATE TABLE IF NOT EXISTS `pest_alert_rule` (
    `pest_alert_rule_id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '预警规则编号',
    `pest_species_id` BIGINT UNSIGNED NOT NULL COMMENT '病虫害种类编号',
    `severity_condition` VARCHAR(24) NULL DEFAULT NULL COMMENT '危害程度条件',
    `area_threshold_m2` DECIMAL(12,2) NULL DEFAULT NULL COMMENT '面积阈值（㎡）',
    `plant_count_threshold` INT UNSIGNED NULL DEFAULT NULL COMMENT '株数预警阈值',
    `is_enabled` TINYINT UNSIGNED NOT NULL DEFAULT 1 COMMENT '是否启用',
    PRIMARY KEY (`pest_alert_rule_id`),
    CONSTRAINT fk_r17_1 FOREIGN KEY (`pest_species_id`) REFERENCES `pest_species` (`pest_species_id`) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT ck_r17_1 CHECK (`severity_condition` IN ('LIGHT', 'MEDIUM', 'HEAVY')),
    CONSTRAINT ck_r17_2 CHECK (is_enabled IN (0, 1)),
    CONSTRAINT ck_r17_3 CHECK (is_enabled = 0 OR severity_condition IS NOT NULL OR area_threshold_m2 IS NOT NULL OR plant_count_threshold IS NOT NULL),
    CONSTRAINT ck_r17_4 CHECK (area_threshold_m2 IS NULL OR area_threshold_m2 >= 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='预警规则';

-- R19 药剂
CREATE TABLE IF NOT EXISTS `pesticide` (
    `pesticide_id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '药剂编号',
    `pesticide_name` VARCHAR(120) NOT NULL COMMENT '药剂名称',
    `stock_unit` VARCHAR(16) NOT NULL COMMENT '库存计量单位',
    `stock_quantity` DECIMAL(12,4) NOT NULL DEFAULT 0 COMMENT '库存余额',
    PRIMARY KEY (`pesticide_id`),
    CONSTRAINT ck_r19_1 CHECK (stock_quantity >= 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='药剂';

-- R18 防治作业
CREATE TABLE IF NOT EXISTS `pest_treatment` (
    `pest_treatment_id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '防治作业编号',
    `pest_monitoring_id` BIGINT UNSIGNED NOT NULL COMMENT '监测记录编号',
    `treatment_type` VARCHAR(24) NOT NULL COMMENT '防治方式',
    `pesticide_id` BIGINT UNSIGNED NULL DEFAULT NULL COMMENT '药剂编号',
    `dose_quantity` DECIMAL(12,4) NULL DEFAULT NULL COMMENT '用药量',
    `dilution_ratio` DECIMAL(12,6) NULL DEFAULT NULL COMMENT '稀释比例',
    `performed_at` DATETIME(3) NOT NULL COMMENT '防治作业时间',
    `treatment_unit_name` VARCHAR(120) NOT NULL COMMENT '作业单位',
    `safety_interval_days` SMALLINT UNSIGNED NULL DEFAULT NULL COMMENT '安全间隔期（天）',
    `effect_result` VARCHAR(24) NULL DEFAULT NULL COMMENT '防治效果评价',
    `effect_reviewed_at` DATETIME(3) NULL DEFAULT NULL COMMENT '效果复核时间',
    PRIMARY KEY (`pest_treatment_id`),
    CONSTRAINT fk_r18_1 FOREIGN KEY (`pest_monitoring_id`) REFERENCES `pest_monitoring` (`pest_monitoring_id`) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT fk_r18_2 FOREIGN KEY (`pesticide_id`) REFERENCES `pesticide` (`pesticide_id`) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT ck_r18_1 CHECK (`treatment_type` IN ('BIOLOGICAL', 'CHEMICAL', 'PHYSICAL')),
    CONSTRAINT ck_r18_2 CHECK (`effect_result` IN ('EFFECTIVE', 'PARTIAL', 'INEFFECTIVE')),
    CONSTRAINT ck_r18_3 CHECK (dose_quantity IS NULL OR dose_quantity > 0),
    CONSTRAINT ck_r18_4 CHECK (dilution_ratio IS NULL OR dilution_ratio > 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='防治作业';

-- R20 灌溉设施
CREATE TABLE IF NOT EXISTS `irrigation_facility` (
    `irrigation_facility_id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '灌溉设施编号',
    `green_space_id` BIGINT UNSIGNED NOT NULL COMMENT '绿地编号',
    `facility_type` VARCHAR(24) NOT NULL COMMENT '设施类型',
    `coverage_area_m2` DECIMAL(12,2) NOT NULL COMMENT '覆盖面积（㎡）',
    `commissioned_at` DATETIME(3) NOT NULL COMMENT '设施投运时间',
    `operating_status` VARCHAR(24) NOT NULL DEFAULT 'NORMAL' COMMENT '设施运行状态',
    PRIMARY KEY (`irrigation_facility_id`),
    CONSTRAINT fk_r20_1 FOREIGN KEY (`green_space_id`) REFERENCES `green_space` (`green_space_id`) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT ck_r20_1 CHECK (`facility_type` IN ('SPRINKLER', 'DRIP', 'INTAKE', 'RESERVOIR', 'PUMP')),
    CONSTRAINT ck_r20_2 CHECK (`operating_status` IN ('NORMAL', 'FAULT', 'DISABLED')),
    CONSTRAINT ck_r20_3 CHECK (coverage_area_m2 >= 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='灌溉设施';

-- R22 灌溉建议
CREATE TABLE IF NOT EXISTS `irrigation_suggestion` (
    `irrigation_suggestion_id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '灌溉建议编号',
    `irrigation_facility_id` BIGINT UNSIGNED NOT NULL COMMENT '灌溉设施编号',
    `generated_at` DATETIME(3) NOT NULL COMMENT '建议生成时间',
    `soil_moisture_summary` TEXT NOT NULL COMMENT '土壤墒情摘要',
    `weather_forecast_summary` TEXT NOT NULL COMMENT '气象预报摘要',
    `confirmed_at` DATETIME(3) NULL DEFAULT NULL COMMENT '确认时间',
    `confirmer_user_account_id` BIGINT UNSIGNED NULL DEFAULT NULL COMMENT '确认账号编号',
    PRIMARY KEY (`irrigation_suggestion_id`),
    CONSTRAINT fk_r22_1 FOREIGN KEY (`irrigation_facility_id`) REFERENCES `irrigation_facility` (`irrigation_facility_id`) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT fk_r22_2 FOREIGN KEY (`confirmer_user_account_id`) REFERENCES `user_account` (`user_account_id`) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT ck_r22_1 CHECK (confirmed_at IS NULL OR confirmed_at >= generated_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='灌溉建议';

-- R21 灌溉记录
CREATE TABLE IF NOT EXISTS `irrigation_log` (
    `irrigation_log_id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '灌溉记录编号',
    `irrigation_facility_id` BIGINT UNSIGNED NOT NULL COMMENT '灌溉设施编号',
    `irrigation_suggestion_id` BIGINT UNSIGNED NULL DEFAULT NULL COMMENT '灌溉建议编号',
    `started_at` DATETIME(3) NOT NULL COMMENT '开始时间',
    `ended_at` DATETIME(3) NOT NULL COMMENT '结束时间',
    `irrigation_method` VARCHAR(24) NOT NULL COMMENT '灌溉方式',
    `water_volume_m3` DECIMAL(12,4) NOT NULL COMMENT '用水量（m³）',
    `water_source_type` VARCHAR(24) NOT NULL COMMENT '水源类型',
    `operator_user_account_id` BIGINT UNSIGNED NOT NULL COMMENT '操作账号编号',
    PRIMARY KEY (`irrigation_log_id`),
    CONSTRAINT uq_r21_1 UNIQUE (`irrigation_suggestion_id`),
    CONSTRAINT fk_r21_1 FOREIGN KEY (`irrigation_facility_id`) REFERENCES `irrigation_facility` (`irrigation_facility_id`) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT fk_r21_2 FOREIGN KEY (`irrigation_suggestion_id`) REFERENCES `irrigation_suggestion` (`irrigation_suggestion_id`) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT fk_r21_3 FOREIGN KEY (`operator_user_account_id`) REFERENCES `user_account` (`user_account_id`) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT ck_r21_1 CHECK (`water_source_type` IN ('TAP', 'RECLAIMED', 'RAIN')),
    CONSTRAINT ck_r21_2 CHECK (started_at <= ended_at),
    CONSTRAINT ck_r21_3 CHECK (water_volume_m3 >= 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='灌溉记录';

-- R23 巡检维修记录
CREATE TABLE IF NOT EXISTS `facility_inspection` (
    `facility_inspection_id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '巡检维修记录编号',
    `irrigation_facility_id` BIGINT UNSIGNED NOT NULL COMMENT '灌溉设施编号',
    `inspected_at` DATETIME(3) NOT NULL COMMENT '巡检时间',
    `inspector_user_account_id` BIGINT UNSIGNED NOT NULL COMMENT '巡检账号编号',
    `issue_description` TEXT NULL DEFAULT NULL COMMENT '发现的问题',
    `resolution_type` VARCHAR(24) NOT NULL COMMENT '巡检处置方式',
    `repair_cost` DECIMAL(12,2) NULL DEFAULT NULL COMMENT '维修费用',
    `completed_at` DATETIME(3) NULL DEFAULT NULL COMMENT '实际完工时间',
    PRIMARY KEY (`facility_inspection_id`),
    CONSTRAINT fk_r23_1 FOREIGN KEY (`irrigation_facility_id`) REFERENCES `irrigation_facility` (`irrigation_facility_id`) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT fk_r23_2 FOREIGN KEY (`inspector_user_account_id`) REFERENCES `user_account` (`user_account_id`) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT ck_r23_1 CHECK (`resolution_type` IN ('ON_SITE', 'REPAIR', 'NONE')),
    CONSTRAINT ck_r23_2 CHECK (repair_cost IS NULL OR repair_cost >= 0),
    CONSTRAINT ck_r23_3 CHECK (completed_at IS NULL OR completed_at >= inspected_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='巡检维修记录';

-- R24 认养对象
CREATE TABLE IF NOT EXISTS `adoption_target` (
    `target_type` VARCHAR(24) NOT NULL COMMENT '认养对象类型',
    `target_id` BIGINT UNSIGNED NOT NULL COMMENT '认养对象编号',
    `green_space_id` BIGINT UNSIGNED NULL DEFAULT NULL COMMENT '绿地编号',
    `ancient_tree_id` BIGINT UNSIGNED NULL DEFAULT NULL COMMENT '古树名木编号',
    `irrigation_facility_id` BIGINT UNSIGNED NULL DEFAULT NULL COMMENT '灌溉设施编号',
    PRIMARY KEY (`target_type`, `target_id`),
    CONSTRAINT fk_r24_1 FOREIGN KEY (`green_space_id`) REFERENCES `green_space` (`green_space_id`) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT fk_r24_2 FOREIGN KEY (`ancient_tree_id`) REFERENCES `ancient_tree` (`ancient_tree_id`) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT fk_r24_3 FOREIGN KEY (`irrigation_facility_id`) REFERENCES `irrigation_facility` (`irrigation_facility_id`) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT ck_r24_1 CHECK (`target_type` IN ('GREEN_SPACE', 'ANCIENT_TREE', 'FACILITY'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='认养对象';

-- R25 认养申请
CREATE TABLE IF NOT EXISTS `adoption_application` (
    `adoption_application_id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '认养申请编号',
    `target_type` VARCHAR(24) NOT NULL COMMENT '认养对象类型',
    `target_id` BIGINT UNSIGNED NOT NULL COMMENT '认养对象编号',
    `applicant_type` VARCHAR(24) NOT NULL COMMENT '申请人类型',
    `applicant_name` VARCHAR(120) NOT NULL COMMENT '申请人名称',
    `contact_info` VARCHAR(128) NOT NULL COMMENT '联系方式',
    `requested_term_years` SMALLINT UNSIGNED NOT NULL COMMENT '认养期限（年）',
    `requested_amount` DECIMAL(12,2) NOT NULL COMMENT '申请认养金额',
    `applied_at` DATETIME(3) NOT NULL COMMENT '申请时间',
    `review_status` VARCHAR(24) NOT NULL DEFAULT 'PENDING' COMMENT '审核状态',
    `reviewer_user_account_id` BIGINT UNSIGNED NULL DEFAULT NULL COMMENT '审核账号编号',
    PRIMARY KEY (`adoption_application_id`),
    CONSTRAINT fk_r25_1 FOREIGN KEY (`target_type`, `target_id`) REFERENCES `adoption_target` (`target_type`, `target_id`) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT fk_r25_2 FOREIGN KEY (`reviewer_user_account_id`) REFERENCES `user_account` (`user_account_id`) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT ck_r25_1 CHECK (`applicant_type` IN ('PERSON', 'ORGANIZATION')),
    CONSTRAINT ck_r25_2 CHECK (`review_status` IN ('PENDING', 'APPROVED', 'REJECTED')),
    CONSTRAINT ck_r25_3 CHECK (requested_term_years > 0),
    CONSTRAINT ck_r25_4 CHECK (requested_amount >= 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='认养申请';

-- R26 认养协议
CREATE TABLE IF NOT EXISTS `adoption_agreement` (
    `adoption_agreement_id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '认养协议编号',
    `adoption_application_id` BIGINT UNSIGNED NOT NULL COMMENT '认养申请编号',
    `signed_at` DATETIME(3) NOT NULL COMMENT '签订时间',
    `agreed_amount` DECIMAL(12,2) NOT NULL COMMENT '协议金额',
    `fulfillment_cycle` VARCHAR(24) NOT NULL COMMENT '履约周期',
    `publication_status` VARCHAR(24) NOT NULL DEFAULT 'UNPUBLISHED' COMMENT '公示状态',
    `effective_start_date` DATE NULL DEFAULT NULL COMMENT '协议生效起始日',
    `effective_end_date` DATE NULL DEFAULT NULL COMMENT '协议生效结束日',
    PRIMARY KEY (`adoption_agreement_id`),
    CONSTRAINT uq_r26_1 UNIQUE (`adoption_application_id`),
    CONSTRAINT fk_r26_1 FOREIGN KEY (`adoption_application_id`) REFERENCES `adoption_application` (`adoption_application_id`) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT ck_r26_1 CHECK (`fulfillment_cycle` IN ('YEAR', 'QUARTER')),
    CONSTRAINT ck_r26_2 CHECK (`publication_status` IN ('UNPUBLISHED', 'PUBLISHED')),
    CONSTRAINT ck_r26_3 CHECK (agreed_amount >= 0),
    CONSTRAINT ck_r26_4 CHECK ((effective_start_date IS NULL AND effective_end_date IS NULL) OR (effective_start_date IS NOT NULL AND effective_end_date IS NOT NULL AND effective_start_date < effective_end_date))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='认养协议';

-- R27 履约记录
CREATE TABLE IF NOT EXISTS `fulfillment_log` (
    `fulfillment_log_id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '履约记录编号',
    `adoption_agreement_id` BIGINT UNSIGNED NOT NULL COMMENT '认养协议编号',
    `cycle_number` INT UNSIGNED NOT NULL COMMENT '履约期次',
    `fulfilled_at` DATETIME(3) NOT NULL COMMENT '履约时间',
    `fulfillment_method` VARCHAR(24) NOT NULL COMMENT '履约方式',
    `fulfillment_details` TEXT NOT NULL COMMENT '履约内容',
    `confirmer_user_account_id` BIGINT UNSIGNED NOT NULL COMMENT '确认账号编号',
    PRIMARY KEY (`fulfillment_log_id`),
    CONSTRAINT fk_r27_1 FOREIGN KEY (`adoption_agreement_id`) REFERENCES `adoption_agreement` (`adoption_agreement_id`) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT fk_r27_2 FOREIGN KEY (`confirmer_user_account_id`) REFERENCES `user_account` (`user_account_id`) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT ck_r27_1 CHECK (`fulfillment_method` IN ('MONEY', 'GOODS', 'VOLUNTEER')),
    CONSTRAINT ck_r27_2 CHECK (cycle_number > 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='履约记录';

-- R28 公众反馈
CREATE TABLE IF NOT EXISTS `public_feedback` (
    `public_feedback_id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '公众反馈编号',
    `reporter_name` VARCHAR(120) NOT NULL COMMENT '反馈人名称',
    `contact_info` VARCHAR(128) NOT NULL COMMENT '联系方式',
    `feedback_type` VARCHAR(24) NOT NULL COMMENT '反馈类型',
    `location_description` VARCHAR(500) NOT NULL COMMENT '位置描述',
    `longitude` DECIMAL(9,6) NULL DEFAULT NULL COMMENT '反馈位置经度',
    `latitude` DECIMAL(8,6) NULL DEFAULT NULL COMMENT '反馈位置纬度',
    `submitted_at` DATETIME(3) NOT NULL COMMENT '反馈提交时间',
    `handling_status` VARCHAR(24) NOT NULL DEFAULT 'PENDING' COMMENT '反馈状态',
    `reply_text` TEXT NULL DEFAULT NULL COMMENT '反馈回复',
    PRIMARY KEY (`public_feedback_id`),
    CONSTRAINT ck_r28_1 CHECK (`feedback_type` IN ('FACILITY', 'PEST', 'SANITATION', 'OTHER')),
    CONSTRAINT ck_r28_2 CHECK (`handling_status` IN ('PENDING', 'PROCESSING', 'CLOSED')),
    CONSTRAINT ck_r28_3 CHECK (longitude IS NULL OR longitude BETWEEN -180 AND 180),
    CONSTRAINT ck_r28_4 CHECK (latitude IS NULL OR latitude BETWEEN -90 AND 90),
    CONSTRAINT ck_r28_5 CHECK (handling_status <> 'CLOSED' OR (reply_text IS NOT NULL AND CHAR_LENGTH(TRIM(reply_text)) > 0))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='公众反馈';

-- R29 反馈处理记录
CREATE TABLE IF NOT EXISTS `feedback_handling_log` (
    `feedback_handling_log_id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '反馈处理记录编号',
    `public_feedback_id` BIGINT UNSIGNED NOT NULL COMMENT '公众反馈编号',
    `responsible_unit_name` VARCHAR(120) NOT NULL COMMENT '责任单位',
    `handled_at` DATETIME(3) NOT NULL COMMENT '反馈处理时间',
    `handling_details` TEXT NOT NULL COMMENT '处理内容',
    PRIMARY KEY (`feedback_handling_log_id`),
    CONSTRAINT fk_r29_1 FOREIGN KEY (`public_feedback_id`) REFERENCES `public_feedback` (`public_feedback_id`) ON DELETE RESTRICT ON UPDATE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='反馈处理记录';

-- R31 系统角色
CREATE TABLE IF NOT EXISTS `role` (
    `role_id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '系统角色编号',
    `role_name` VARCHAR(120) NOT NULL COMMENT '角色名称',
    PRIMARY KEY (`role_id`),
    CONSTRAINT uq_r31_1 UNIQUE (`role_name`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='系统角色';

-- R32 账号角色
CREATE TABLE IF NOT EXISTS `user_role` (
    `user_account_id` BIGINT UNSIGNED NOT NULL COMMENT '系统账号编号',
    `role_id` BIGINT UNSIGNED NOT NULL COMMENT '系统角色编号',
    PRIMARY KEY (`user_account_id`, `role_id`),
    CONSTRAINT fk_r32_1 FOREIGN KEY (`user_account_id`) REFERENCES `user_account` (`user_account_id`) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT fk_r32_2 FOREIGN KEY (`role_id`) REFERENCES `role` (`role_id`) ON DELETE RESTRICT ON UPDATE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='账号角色';

-- R33 敏感操作审计
CREATE TABLE IF NOT EXISTS `audit_event` (
    `audit_event_id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '敏感操作审计编号',
    `operator_user_account_id` BIGINT UNSIGNED NOT NULL COMMENT '操作账号编号',
    `occurred_at` DATETIME(3) NOT NULL COMMENT '审计发生时间',
    `action_type` VARCHAR(24) NOT NULL COMMENT '审计操作类型',
    `object_type` VARCHAR(64) NOT NULL COMMENT '审计对象类型',
    `object_key` VARCHAR(128) NOT NULL COMMENT '审计对象标识',
    `change_summary` TEXT NOT NULL COMMENT '变更摘要',
    PRIMARY KEY (`audit_event_id`),
    CONSTRAINT fk_r33_1 FOREIGN KEY (`operator_user_account_id`) REFERENCES `user_account` (`user_account_id`) ON DELETE RESTRICT ON UPDATE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='敏感操作审计';

-- R34 病虫害易发季节
CREATE TABLE IF NOT EXISTS `pest_susceptible_season` (
    `pest_species_id` BIGINT UNSIGNED NOT NULL COMMENT '病虫害种类编号',
    `season_code` VARCHAR(24) NOT NULL COMMENT '易发季节代码',
    PRIMARY KEY (`pest_species_id`, `season_code`),
    CONSTRAINT fk_r34_1 FOREIGN KEY (`pest_species_id`) REFERENCES `pest_species` (`pest_species_id`) ON DELETE CASCADE ON UPDATE RESTRICT,
    CONSTRAINT ck_r34_1 CHECK (`season_code` IN ('SPRING', 'SUMMER', 'AUTUMN', 'WINTER'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='病虫害易发季节';

DELIMITER $$
DROP TRIGGER IF EXISTS trg_r5_bi$$
CREATE TRIGGER trg_r5_bi BEFORE INSERT ON `work_order` FOR EACH ROW
BEGIN
    IF NOT (NEW.parent_work_order_id IS NULL OR NEW.parent_work_order_id <> NEW.work_order_id) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'work order cannot reference itself';
    END IF;
    IF NOT ((NEW.acceptance_result IS NULL AND NEW.acceptor_user_account_id IS NULL AND NEW.acceptance_at IS NULL) OR (NEW.acceptance_result IS NOT NULL AND NEW.acceptor_user_account_id IS NOT NULL AND NEW.acceptance_at IS NOT NULL AND NEW.completed_at IS NOT NULL)) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'acceptance fields must occur together after completion';
    END IF;
    IF NOT (NEW.order_status <> 'ACCEPTED' OR (NEW.acceptance_result IS NOT NULL AND NEW.acceptance_result = 'PASS')) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'accepted work order requires PASS result';
    END IF;
END$$

DROP TRIGGER IF EXISTS trg_r5_bu$$
CREATE TRIGGER trg_r5_bu BEFORE UPDATE ON `work_order` FOR EACH ROW
BEGIN
    IF NOT (NEW.parent_work_order_id IS NULL OR NEW.parent_work_order_id <> NEW.work_order_id) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'work order cannot reference itself';
    END IF;
    IF NOT ((NEW.acceptance_result IS NULL AND NEW.acceptor_user_account_id IS NULL AND NEW.acceptance_at IS NULL) OR (NEW.acceptance_result IS NOT NULL AND NEW.acceptor_user_account_id IS NOT NULL AND NEW.acceptance_at IS NOT NULL AND NEW.completed_at IS NOT NULL)) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'acceptance fields must occur together after completion';
    END IF;
    IF NOT (NEW.order_status <> 'ACCEPTED' OR (NEW.acceptance_result IS NOT NULL AND NEW.acceptance_result = 'PASS')) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'accepted work order requires PASS result';
    END IF;
END$$

DROP TRIGGER IF EXISTS trg_r18_bi$$
CREATE TRIGGER trg_r18_bi BEFORE INSERT ON `pest_treatment` FOR EACH ROW
BEGIN
    IF NOT (NEW.treatment_type <> 'CHEMICAL' OR (NEW.pesticide_id IS NOT NULL AND NEW.safety_interval_days IS NOT NULL)) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'chemical treatment requires pesticide and interval';
    END IF;
END$$

DROP TRIGGER IF EXISTS trg_r18_bu$$
CREATE TRIGGER trg_r18_bu BEFORE UPDATE ON `pest_treatment` FOR EACH ROW
BEGIN
    IF NOT (NEW.treatment_type <> 'CHEMICAL' OR (NEW.pesticide_id IS NOT NULL AND NEW.safety_interval_days IS NOT NULL)) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'chemical treatment requires pesticide and interval';
    END IF;
END$$

DROP TRIGGER IF EXISTS trg_r22_bi$$
CREATE TRIGGER trg_r22_bi BEFORE INSERT ON `irrigation_suggestion` FOR EACH ROW
BEGIN
    IF NOT ((NEW.confirmed_at IS NULL) = (NEW.confirmer_user_account_id IS NULL)) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'confirmation time and account must occur together';
    END IF;
END$$

DROP TRIGGER IF EXISTS trg_r22_bu$$
CREATE TRIGGER trg_r22_bu BEFORE UPDATE ON `irrigation_suggestion` FOR EACH ROW
BEGIN
    IF NOT ((NEW.confirmed_at IS NULL) = (NEW.confirmer_user_account_id IS NULL)) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'confirmation time and account must occur together';
    END IF;
END$$

DROP TRIGGER IF EXISTS trg_r24_bi$$
CREATE TRIGGER trg_r24_bi BEFORE INSERT ON `adoption_target` FOR EACH ROW
BEGIN
    IF NOT ((NEW.target_type = 'GREEN_SPACE' AND NEW.green_space_id <=> NEW.target_id AND NEW.ancient_tree_id IS NULL AND NEW.irrigation_facility_id IS NULL) OR (NEW.target_type = 'ANCIENT_TREE' AND NEW.ancient_tree_id <=> NEW.target_id AND NEW.green_space_id IS NULL AND NEW.irrigation_facility_id IS NULL) OR (NEW.target_type = 'FACILITY' AND NEW.irrigation_facility_id <=> NEW.target_id AND NEW.green_space_id IS NULL AND NEW.ancient_tree_id IS NULL)) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'adoption type and ID do not match';
    END IF;
END$$

DROP TRIGGER IF EXISTS trg_r24_bu$$
CREATE TRIGGER trg_r24_bu BEFORE UPDATE ON `adoption_target` FOR EACH ROW
BEGIN
    IF NOT ((NEW.target_type = 'GREEN_SPACE' AND NEW.green_space_id <=> NEW.target_id AND NEW.ancient_tree_id IS NULL AND NEW.irrigation_facility_id IS NULL) OR (NEW.target_type = 'ANCIENT_TREE' AND NEW.ancient_tree_id <=> NEW.target_id AND NEW.green_space_id IS NULL AND NEW.irrigation_facility_id IS NULL) OR (NEW.target_type = 'FACILITY' AND NEW.irrigation_facility_id <=> NEW.target_id AND NEW.green_space_id IS NULL AND NEW.ancient_tree_id IS NULL)) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'adoption type and ID do not match';
    END IF;
END$$

DELIMITER ;
INSERT INTO `role` (role_name) VALUES
    ('系统管理员'),
    ('绿地资源管理员'),
    ('养护班组长'),
    ('植保技术员'),
    ('设施运维人员'),
    ('园林管理机构人员'),
    ('公众用户')
ON DUPLICATE KEY UPDATE role_name = `role`.role_name;
