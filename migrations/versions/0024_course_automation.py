"""Database guards and procedures for the five business groups."""

from alembic import op

revision = "0024_course_automation"
down_revision = "0023_course_views"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TRIGGER trg_rejuvenation_review_guard BEFORE UPDATE ON tree_rejuvenation
        FOR EACH ROW
        BEGIN
          IF OLD.review_status IN ('APPROVED','REJECTED') AND NEW.review_status <> OLD.review_status THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Final rejuvenation review cannot be changed';
          END IF;
        END
    """)
    op.execute("""
        CREATE PROCEDURE sp_scan_work_order_notices(IN p_now DATETIME(3))
        SQL SECURITY INVOKER MODIFIES SQL DATA
        BEGIN
          INSERT INTO work_order_notice(work_order_id,notice_type,threshold_at,generated_at)
          SELECT w.work_order_id,'OVERDUE_ESCALATION',DATE_ADD(w.due_at,INTERVAL 24 HOUR),p_now
          FROM work_order w WHERE w.order_status IN ('PENDING_DISPATCH','DISPATCHED','IN_PROGRESS')
            AND w.completed_at IS NULL AND w.due_at <= DATE_SUB(p_now,INTERVAL 24 HOUR)
          ORDER BY w.work_order_id
          ON DUPLICATE KEY UPDATE generated_at=work_order_notice.generated_at;
          INSERT INTO work_order_notice(work_order_id,notice_type,threshold_at,generated_at)
          SELECT w.work_order_id,'ASSIGNMENT_REMINDER',DATE_ADD(w.dispatched_at,INTERVAL 24 HOUR),p_now
          FROM work_order w WHERE w.order_status='DISPATCHED' AND w.assignment_accepted_at IS NULL
            AND w.dispatched_at <= DATE_SUB(p_now,INTERVAL 24 HOUR)
          ORDER BY w.work_order_id
          ON DUPLICATE KEY UPDATE generated_at=work_order_notice.generated_at;
        END
    """)
    op.execute("""
        CREATE PROCEDURE sp_pest_effect_review_tasks(IN p_local_date DATE)
        SQL SECURITY INVOKER READS SQL DATA
        SELECT t.pest_treatment_id,m.green_space_id,
               DATE_ADD(DATE(DATE_ADD(t.performed_at,INTERVAL 8 HOUR)),INTERVAL 7 DAY) AS first_review_day,
               DATE_ADD(DATE(DATE_ADD(t.performed_at,INTERVAL 8 HOUR)),INTERVAL 15 DAY) AS last_review_day,
               DATEDIFF(p_local_date,DATE_ADD(t.performed_at,INTERVAL 8 HOUR))>15 AS review_late
        FROM pest_treatment t JOIN pest_monitoring m USING (pest_monitoring_id)
        WHERE t.effect_reviewed_at IS NULL AND t.effect_result IS NULL
          AND DATEDIFF(p_local_date,DATE_ADD(t.performed_at,INTERVAL 8 HOUR))>=7
        ORDER BY last_review_day,t.pest_treatment_id
    """)
    op.execute("""
        CREATE PROCEDURE sp_irrigation_open_faults()
        SQL SECURITY INVOKER READS SQL DATA
        SELECT f.irrigation_facility_id,f.operating_status,COUNT(*) AS open_fault_count
        FROM irrigation_facility f JOIN facility_inspection i USING (irrigation_facility_id)
        WHERE i.resolution_type='REPAIR' AND i.completed_at IS NULL
        GROUP BY f.irrigation_facility_id,f.operating_status ORDER BY f.irrigation_facility_id
    """)
    op.execute("""
        CREATE TRIGGER trg_feedback_closure_guard BEFORE UPDATE ON public_feedback
        FOR EACH ROW
        BEGIN
          IF OLD.handling_status='CLOSED' AND NEW.handling_status<>'CLOSED' THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Closed feedback cannot be reopened';
          END IF;
          IF NEW.handling_status='CLOSED' AND OLD.handling_status<>'CLOSED'
             AND NOT EXISTS (SELECT 1 FROM feedback_handling_log WHERE public_feedback_id=OLD.public_feedback_id) THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Closing feedback requires a handling log';
          END IF;
        END
    """)
    op.execute("""
        CREATE TRIGGER trg_feedback_initial_state_guard BEFORE INSERT ON public_feedback
        FOR EACH ROW
        BEGIN
          IF NEW.handling_status='CLOSED' THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='New feedback cannot be closed';
          END IF;
        END
    """)


def downgrade():
    for name in ("trg_feedback_initial_state_guard", "trg_feedback_closure_guard", "trg_rejuvenation_review_guard"):
        op.execute(f"DROP TRIGGER {name}")
    for name in ("sp_irrigation_open_faults", "sp_pest_effect_review_tasks", "sp_scan_work_order_notices"):
        op.execute(f"DROP PROCEDURE {name}")
