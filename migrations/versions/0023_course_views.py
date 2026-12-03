"""Provide field-limited projections used in the five course-design modules."""

from alembic import op

revision = "0023_course_views"
down_revision = "0022_inventory_reversals"
branch_labels = None
depends_on = None

VIEWS = {
    "v_resource_grades": """
        SELECT district_name,maintenance_grade,COUNT(*) AS space_count,SUM(area_m2) AS area_m2
        FROM green_space GROUP BY district_name,maintenance_grade
    """,
    "v_resource_tree_health": """
        SELECT t.ancient_tree_id,t.green_space_id,g.district_name,
               t.species_name,t.protection_grade,t.growth_status
        FROM ancient_tree t LEFT JOIN green_space g USING (green_space_id)
    """,
    "v_resource_history": """
        SELECT 'REJUVENATION' AS event_type,r.tree_rejuvenation_id AS event_id,t.green_space_id,
               t.ancient_tree_id,r.implemented_at AS event_at,r.review_status
        FROM tree_rejuvenation r JOIN ancient_tree t USING (ancient_tree_id)
        UNION ALL
        SELECT 'GREEN_CHANGE',green_space_change_id,green_space_id,NULL,requested_at,review_status
        FROM green_space_change
    """,
    "v_work_team_queue": """
        SELECT work_order_id,maintenance_team_id,green_space_id,order_status,dispatched_at,due_at
        FROM work_order WHERE order_status IN ('DISPATCHED','IN_PROGRESS')
    """,
    "v_work_order_hours": """
        SELECT w.work_order_id,w.maintenance_team_id,w.green_space_id,w.due_at,w.completed_at,
               w.acceptance_at,w.acceptance_result,SUM(l.labor_hours) AS labor_hours
        FROM work_order w LEFT JOIN work_log l USING (work_order_id)
        WHERE w.order_status<>'VOID' GROUP BY w.work_order_id,w.maintenance_team_id,w.green_space_id,
              w.due_at,w.completed_at,w.acceptance_at,w.acceptance_result
    """,
    "v_work_escalations": """
        SELECT w.work_order_id,w.green_space_id,w.maintenance_team_id,n.notice_type,n.threshold_at,n.generated_at
        FROM work_order_notice n JOIN work_order w USING (work_order_id)
        WHERE w.order_status<>'VOID' AND w.completed_at IS NULL
          AND (n.notice_type<>'ASSIGNMENT_REMINDER' OR w.order_status='DISPATCHED')
    """,
    "v_pest_pending_review": """
        SELECT pest_monitoring_id,green_space_id,plant_species_id,pest_species_id,severity,observed_at
        FROM pest_monitoring WHERE review_status='PENDING'
    """,
    "v_pest_alert_review_tasks": """
        SELECT m.pest_monitoring_id,m.green_space_id,'ALERT' AS task_type,m.pest_monitoring_id AS task_id,
               a.evaluated_at AS event_at
        FROM pest_monitoring m JOIN pest_alert_evaluation a USING (pest_monitoring_id)
        WHERE JSON_LENGTH(a.matching_rules)>0
        UNION ALL
        SELECT m.pest_monitoring_id,m.green_space_id,'EFFECT_REVIEW',t.pest_treatment_id,t.performed_at
        FROM pest_monitoring m JOIN pest_treatment t USING (pest_monitoring_id)
        WHERE t.effect_reviewed_at IS NULL
    """,
    "v_pest_monthly_occurrence": """
        SELECT green_space_id,pest_species_id,DATE_FORMAT(DATE_ADD(observed_at,INTERVAL 8 HOUR),'%Y-%m') AS local_month,
               COUNT(*) AS observation_count,SUM(affected_area_m2) AS area_m2,SUM(affected_plant_count) AS plant_count
        FROM pest_monitoring WHERE review_status='APPROVED'
        GROUP BY green_space_id,pest_species_id,local_month
    """,
    "v_irrigation_open_repairs": """
        SELECT i.facility_inspection_id,i.irrigation_facility_id,f.green_space_id,i.inspected_at
        FROM facility_inspection i JOIN irrigation_facility f USING (irrigation_facility_id)
        WHERE i.resolution_type='REPAIR' AND i.completed_at IS NULL
    """,
    "v_irrigation_facility_water": """
        SELECT f.irrigation_facility_id,f.green_space_id,
               DATE_FORMAT(DATE_ADD(l.started_at,INTERVAL 8 HOUR),'%Y-%m') AS local_month,
               SUM(l.water_volume_m3) AS total_m3,
               SUM(CASE WHEN l.water_source_type='RECLAIMED' THEN l.water_volume_m3 ELSE 0 END) AS reclaimed_m3
        FROM irrigation_log l JOIN irrigation_facility f USING (irrigation_facility_id)
        GROUP BY f.irrigation_facility_id,f.green_space_id,local_month
    """,
    "v_irrigation_green_water": """
        SELECT green_space_id,local_month,SUM(total_m3) AS total_m3,SUM(reclaimed_m3) AS reclaimed_m3,
               SUM(reclaimed_m3)/NULLIF(SUM(total_m3),0) AS reclaimed_ratio
        FROM v_irrigation_facility_water GROUP BY green_space_id,local_month
    """,
    "v_public_adoption": """
        SELECT a.target_type,a.target_id,
               CASE a.target_type WHEN 'GREEN_SPACE' THEN g.name WHEN 'ANCIENT_TREE' THEN t.species_name
                    ELSE CASE f.facility_type WHEN 'SPRINKLER' THEN '喷灌设施' WHEN 'DRIP' THEN '滴灌设施'
                         WHEN 'INTAKE' THEN '取水设施' WHEN 'RESERVOIR' THEN '蓄水设施' WHEN 'PUMP' THEN '泵站设施' END END
                    AS display_name,
               b.effective_start_date,b.effective_end_date,b.fulfillment_cycle
        FROM adoption_agreement b JOIN adoption_application x USING (adoption_application_id)
        JOIN adoption_target a ON a.target_type=x.target_type AND a.target_id=x.target_id
        LEFT JOIN green_space g ON g.green_space_id=a.green_space_id
        LEFT JOIN ancient_tree t ON t.ancient_tree_id=a.ancient_tree_id
        LEFT JOIN irrigation_facility f ON f.irrigation_facility_id=a.irrigation_facility_id
        WHERE b.publication_status='PUBLISHED' AND b.effective_start_date IS NOT NULL AND b.effective_end_date IS NOT NULL
    """,
    "v_adoption_fulfillment": """
        SELECT x.applicant_user_account_id,b.adoption_agreement_id,h.fulfillment_log_id,
               h.cycle_number,h.fulfilled_at,h.fulfillment_method
        FROM fulfillment_log h JOIN adoption_agreement b USING (adoption_agreement_id)
        JOIN adoption_application x USING (adoption_application_id)
        WHERE x.applicant_user_account_id IS NOT NULL
    """,
    "v_feedback_handling_totals": """
        SELECT feedback_type,handling_status,COUNT(*) AS feedback_count
        FROM public_feedback GROUP BY feedback_type,handling_status
    """,
}


def upgrade():
    for name, query in VIEWS.items():
        op.execute(f"CREATE SQL SECURITY DEFINER VIEW {name} AS {query}")


def downgrade():
    for name in reversed(VIEWS):
        op.execute(f"DROP VIEW {name}")
