-- MySQL 8.0.44. Run against a migrated course database.
-- Each A/B pair returns the same columns and order.

-- RES 1. Grade totals. COUNT(*) is per green-space row.
SELECT district_name,maintenance_grade,space_count,area_m2
FROM v_resource_grades ORDER BY district_name,maintenance_grade;
SELECT district_name,maintenance_grade,COUNT(*) AS space_count,SUM(area_m2) AS area_m2
FROM green_space GROUP BY district_name,maintenance_grade ORDER BY district_name,maintenance_grade;

-- RES 2. Tree health. LEFT JOIN retains independently located trees.
SELECT ancient_tree_id,green_space_id,district_name,species_name,protection_grade,growth_status
FROM v_resource_tree_health ORDER BY ancient_tree_id;
SELECT t.ancient_tree_id,t.green_space_id,
       (SELECT g.district_name FROM green_space g WHERE g.green_space_id=t.green_space_id) AS district_name,
       t.species_name,t.protection_grade,t.growth_status
FROM ancient_tree t ORDER BY t.ancient_tree_id;

-- RES 3. Approved rejuvenations in a local calendar year. Count records, never joined tree duplicates.
SET @year = 2026;
SELECT t.ancient_tree_id,g.name AS green_name,COUNT(r.tree_rejuvenation_id) AS approved_count
FROM ancient_tree t LEFT JOIN green_space g USING (green_space_id)
LEFT JOIN tree_rejuvenation r ON r.ancient_tree_id=t.ancient_tree_id AND r.review_status='APPROVED'
    AND YEAR(DATE_ADD(r.implemented_at,INTERVAL 8 HOUR))=@year
GROUP BY t.ancient_tree_id,g.name ORDER BY t.ancient_tree_id;
SELECT t.ancient_tree_id,g.name AS green_name,COALESCE(r.approved_count,0) AS approved_count
FROM ancient_tree t LEFT JOIN green_space g USING (green_space_id)
LEFT JOIN (SELECT ancient_tree_id,COUNT(*) AS approved_count FROM tree_rejuvenation
           WHERE review_status='APPROVED' AND YEAR(DATE_ADD(implemented_at,INTERVAL 8 HOUR))=@year
           GROUP BY ancient_tree_id) r USING (ancient_tree_id) ORDER BY t.ancient_tree_id;

-- WO 1. A source plan is optional. R14 provides at most one matching row.
SELECT w.work_order_id,g.name AS green_name,p.maintenance_plan_id,p.review_status
FROM work_order w JOIN green_space g USING (green_space_id)
LEFT JOIN work_order_plan a USING (work_order_id)
LEFT JOIN maintenance_plan p ON p.maintenance_plan_id=a.maintenance_plan_id
ORDER BY w.work_order_id;
WITH linked AS (
    SELECT r.work_order_id,p.maintenance_plan_id,p.review_status
    FROM work_order_plan r JOIN maintenance_plan p USING (maintenance_plan_id)
)
SELECT w.work_order_id,g.name AS green_name,l.maintenance_plan_id,l.review_status
FROM work_order w JOIN green_space g USING (green_space_id) LEFT JOIN linked l USING (work_order_id)
ORDER BY w.work_order_id;

-- WO 2. Average of per-order totals for completed, non-void orders with logs.
SELECT maintenance_team_id,AVG(labor_hours) AS average_hours
FROM v_work_order_hours WHERE completed_at IS NOT NULL AND labor_hours IS NOT NULL
GROUP BY maintenance_team_id ORDER BY maintenance_team_id;
SELECT maintenance_team_id,AVG(hours) AS average_hours
FROM (SELECT w.work_order_id,w.maintenance_team_id,SUM(l.labor_hours) AS hours
      FROM work_order w JOIN work_log l USING (work_order_id)
      WHERE w.completed_at IS NOT NULL AND w.order_status<>'VOID'
      GROUP BY w.work_order_id,w.maintenance_team_id) totals
GROUP BY maintenance_team_id ORDER BY maintenance_team_id;

-- WO 3. Notices still relevant to the current order status.
SELECT work_order_id,notice_type,threshold_at FROM v_work_escalations ORDER BY work_order_id,notice_type;
SELECT n.work_order_id,n.notice_type,n.threshold_at FROM work_order_notice n
WHERE EXISTS (SELECT 1 FROM work_order w WHERE w.work_order_id=n.work_order_id
              AND w.order_status<>'VOID' AND w.completed_at IS NULL
              AND (n.notice_type<>'ASSIGNMENT_REMINDER' OR w.order_status='DISPATCHED'))
ORDER BY n.work_order_id,n.notice_type;

-- PEST 1. A saved match is distinct from the separate manual review.
SELECT m.pest_monitoring_id,g.name AS green_name,p.chinese_name,a.evaluated_at
FROM pest_alert_evaluation a JOIN pest_monitoring m USING (pest_monitoring_id)
JOIN green_space g USING (green_space_id) JOIN pest_species p USING (pest_species_id)
WHERE JSON_LENGTH(a.matching_rules)>0 ORDER BY m.pest_monitoring_id;
WITH hits AS (SELECT pest_monitoring_id,evaluated_at FROM pest_alert_evaluation WHERE JSON_LENGTH(matching_rules)>0)
SELECT h.pest_monitoring_id,g.name AS green_name,p.chinese_name,h.evaluated_at
FROM hits h JOIN pest_monitoring m USING (pest_monitoring_id)
JOIN green_space g USING (green_space_id) JOIN pest_species p USING (pest_species_id) ORDER BY h.pest_monitoring_id;

-- PEST 2. Multiple treatments retain independent effect outcomes.
SELECT m.pest_monitoring_id,COUNT(t.pest_treatment_id) AS treatment_count,
       COUNT(t.effect_result) AS review_count FROM pest_monitoring m
LEFT JOIN pest_treatment t USING (pest_monitoring_id)
GROUP BY m.pest_monitoring_id ORDER BY m.pest_monitoring_id;
SELECT m.pest_monitoring_id,
       (SELECT COUNT(*) FROM pest_treatment t WHERE t.pest_monitoring_id=m.pest_monitoring_id) AS treatment_count,
       (SELECT COUNT(effect_result) FROM pest_treatment t WHERE t.pest_monitoring_id=m.pest_monitoring_id) AS review_count
FROM pest_monitoring m ORDER BY m.pest_monitoring_id;

-- PEST 3. Occurrence counts and independent measurement totals by local month.
SELECT green_space_id,pest_species_id,local_month,observation_count,area_m2,plant_count
FROM v_pest_monthly_occurrence ORDER BY green_space_id,pest_species_id,local_month;
WITH observations AS (
    SELECT green_space_id,pest_species_id,observed_at,affected_area_m2,affected_plant_count
    FROM pest_monitoring WHERE review_status='APPROVED'
)
SELECT green_space_id,pest_species_id,DATE_FORMAT(DATE_ADD(observed_at,INTERVAL 8 HOUR),'%Y-%m') AS local_month,
       COUNT(*) AS observation_count,SUM(affected_area_m2) AS area_m2,SUM(affected_plant_count) AS plant_count
FROM observations GROUP BY green_space_id,pest_species_id,local_month ORDER BY green_space_id,pest_species_id,local_month;

-- IRR 1. Open repair count preserves multiple faults per facility.
SELECT f.irrigation_facility_id,g.name AS green_name,COUNT(r.facility_inspection_id) AS open_faults
FROM irrigation_facility f JOIN green_space g USING (green_space_id)
LEFT JOIN v_irrigation_open_repairs r USING (irrigation_facility_id)
GROUP BY f.irrigation_facility_id,g.name ORDER BY f.irrigation_facility_id;
SELECT f.irrigation_facility_id,g.name AS green_name,
       (SELECT COUNT(*) FROM facility_inspection i WHERE i.irrigation_facility_id=f.irrigation_facility_id
        AND i.resolution_type='REPAIR' AND i.completed_at IS NULL) AS open_faults
FROM irrigation_facility f JOIN green_space g USING (green_space_id) ORDER BY f.irrigation_facility_id;

-- IRR 2. Water by facility and month of actual start.
SELECT irrigation_facility_id,green_space_id,local_month,total_m3,reclaimed_m3
FROM v_irrigation_facility_water ORDER BY irrigation_facility_id,local_month;
SELECT f.irrigation_facility_id,f.green_space_id,DATE_FORMAT(DATE_ADD(l.started_at,INTERVAL 8 HOUR),'%Y-%m') AS local_month,
       SUM(l.water_volume_m3) AS total_m3,
       SUM(CASE WHEN l.water_source_type='RECLAIMED' THEN l.water_volume_m3 ELSE 0 END) AS reclaimed_m3
FROM irrigation_log l JOIN irrigation_facility f USING (irrigation_facility_id)
GROUP BY f.irrigation_facility_id,f.green_space_id,local_month ORDER BY f.irrigation_facility_id,local_month;

-- IRR 3. Calculate ratio after aggregating volumes, never average per-facility ratios.
SELECT green_space_id,local_month,total_m3,reclaimed_m3,reclaimed_ratio
FROM v_irrigation_green_water ORDER BY green_space_id,local_month;
WITH volumes AS (
    SELECT f.green_space_id,DATE_FORMAT(DATE_ADD(l.started_at,INTERVAL 8 HOUR),'%Y-%m') AS local_month,
           SUM(l.water_volume_m3) AS total_m3,
           SUM(CASE WHEN l.water_source_type='RECLAIMED' THEN l.water_volume_m3 ELSE 0 END) AS reclaimed_m3
    FROM irrigation_log l JOIN irrigation_facility f USING (irrigation_facility_id)
    GROUP BY f.green_space_id,local_month
)
SELECT green_space_id,local_month,total_m3,reclaimed_m3,reclaimed_m3/NULLIF(total_m3,0) AS reclaimed_ratio
FROM volumes ORDER BY green_space_id,local_month;

-- PUB 1. Signed agreement ranges and source targets with no applicant details.
SELECT b.adoption_agreement_id,a.target_type,a.target_id,b.effective_start_date,b.effective_end_date
FROM adoption_agreement b JOIN adoption_application x USING (adoption_application_id)
JOIN adoption_target a ON a.target_type=x.target_type AND a.target_id=x.target_id ORDER BY b.adoption_agreement_id;
WITH signed AS (
    SELECT b.adoption_agreement_id,x.target_type,x.target_id,b.effective_start_date,b.effective_end_date
    FROM adoption_agreement b JOIN adoption_application x USING (adoption_application_id)
)
SELECT s.adoption_agreement_id,s.target_type,s.target_id,s.effective_start_date,s.effective_end_date
FROM signed s WHERE EXISTS (SELECT 1 FROM adoption_target a WHERE a.target_type=s.target_type AND a.target_id=s.target_id)
ORDER BY s.adoption_agreement_id;

-- PUB 2. Same-period fulfillment methods are counted separately.
SELECT adoption_agreement_id,cycle_number,COUNT(*) AS record_count,COUNT(DISTINCT fulfillment_method) AS method_count
FROM fulfillment_log GROUP BY adoption_agreement_id,cycle_number ORDER BY adoption_agreement_id,cycle_number;
WITH methods AS (
    SELECT adoption_agreement_id,cycle_number,fulfillment_method,COUNT(*) AS records
    FROM fulfillment_log GROUP BY adoption_agreement_id,cycle_number,fulfillment_method
)
SELECT adoption_agreement_id,cycle_number,SUM(records) AS record_count,COUNT(*) AS method_count
FROM methods GROUP BY adoption_agreement_id,cycle_number ORDER BY adoption_agreement_id,cycle_number;

-- PUB 3. Closure and number of handling records; cases without logs are retained.
SELECT f.public_feedback_id,f.handling_status,COUNT(h.feedback_handling_log_id) AS log_count
FROM public_feedback f LEFT JOIN feedback_handling_log h USING (public_feedback_id)
GROUP BY f.public_feedback_id,f.handling_status ORDER BY f.public_feedback_id;
SELECT f.public_feedback_id,f.handling_status,
       (SELECT COUNT(*) FROM feedback_handling_log h WHERE h.public_feedback_id=f.public_feedback_id) AS log_count
FROM public_feedback f ORDER BY f.public_feedback_id;
