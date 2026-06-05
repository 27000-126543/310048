import asyncio
from datetime import datetime, timedelta
from typing import List, Dict, Any

from celery.utils.log import get_task_logger
from sqlalchemy import select

from app.core.database import get_sync_db
from app.models.evidence import Evidence, EvidenceStatus, EvidenceAuditLog
from app.services.evidence_service import EvidenceService
from app.tasks.celery_app import celery_app

logger = get_task_logger(__name__)


@celery_app.task(name="app.tasks.evidence_tasks.check_correction_deadlines", bind=True, max_retries=3)
def check_correction_deadlines(self):
    """定时检查证据补正期限，超期自动标记为撤回"""
    logger.info("开始检查证据补正期限...")

    try:
        db = next(get_sync_db())

        now = datetime.utcnow()
        logger.info(f"当前时间: {now.isoformat()}")

        result = db.execute(
            select(Evidence).where(
                Evidence.status == EvidenceStatus.NEEDS_CORRECTION,
                Evidence.correction_deadline.isnot(None),
            )
        )
        evidences_needing_correction = result.scalars().all()

        logger.info(f"发现 {len(evidences_needing_correction)} 条待补正证据")

        withdrawn_count = 0
        for evidence in evidences_needing_correction:
            if evidence.correction_deadline <= now:
                logger.warning(
                    f"证据 {evidence.id} ({evidence.title}) 补正期限已过 "
                    f"(截止: {evidence.correction_deadline.isoformat()})，自动撤回"
                )

                evidence.status = EvidenceStatus.WITHDRAWN
                existing_meta = evidence.extra_data or {}
                existing_meta['withdraw_reason'] = f"补正期限已过（{evidence.correction_deadline}），自动撤回"
                existing_meta['auto_withdrawn_at'] = now.isoformat()
                evidence.extra_data = existing_meta

                audit_log = EvidenceAuditLog(
                    evidence_id=evidence.id,
                    action="auto_withdraw",
                    action_by=None,
                    details={
                        "reason": "补正期限已过，自动撤回",
                        "deadline": evidence.correction_deadline.isoformat(),
                        "withdrawn_at": now.isoformat(),
                    },
                )
                db.add(audit_log)
                withdrawn_count += 1

        db.commit()

        logger.info(f"证据补正期限检查完成，共自动撤回 {withdrawn_count} 条超期证据")

        return {
            "status": "success",
            "checked_count": len(evidences_needing_correction),
            "withdrawn_count": withdrawn_count,
            "timestamp": now.isoformat(),
        }

    except Exception as e:
        logger.error(f"检查证据补正期限失败: {str(e)}", exc_info=True)
        raise self.retry(exc=e, countdown=60)


@celery_app.task(name="app.tasks.evidence_tasks.send_deadline_reminders", bind=True, max_retries=2)
def send_deadline_reminders(self, hours_before: int = 24):
    """发送补正期限提醒"""
    logger.info(f"开始发送补正期限提醒（提前 {hours_before} 小时）...")

    try:
        db = next(get_sync_db())

        now = datetime.utcnow()
        deadline_threshold = now + timedelta(hours=hours_before)

        result = db.execute(
            select(Evidence).where(
                Evidence.status == EvidenceStatus.NEEDS_CORRECTION,
                Evidence.correction_deadline.isnot(None),
                Evidence.correction_deadline > now,
                Evidence.correction_deadline <= deadline_threshold,
            )
        )
        evidences = result.scalars().all()

        logger.info(f"发现 {len(evidences)} 条证据需要发送补正提醒")

        reminders_sent = []
        for evidence in evidences:
            remaining = evidence.correction_deadline - now
            remaining_hours = remaining.total_seconds() / 3600

            logger.info(
                f"发送提醒: 证据 {evidence.id} ({evidence.title}), "
                f"剩余 {remaining_hours:.1f} 小时, "
                f"补正次数: {evidence.correction_count or 0}"
            )

            reminder_data = {
                "evidence_id": evidence.id,
                "title": evidence.title,
                "case_id": evidence.case_id,
                "deadline": evidence.correction_deadline.isoformat(),
                "remaining_hours": remaining_hours,
                "correction_count": evidence.correction_count or 0,
                "submitter_id": evidence.submitter_id,
                "submitter_name": evidence.submitter_name,
                "correction_requirements": evidence.correction_requirements,
            }

            celery_app.send_task(
                "app.tasks.notification_tasks.send_evidence_deadline_reminder",
                args=[reminder_data],
                queue="notifications",
            )

            reminders_sent.append(reminder_data)

        logger.info(f"补正提醒发送完成，共发送 {len(reminders_sent)} 条提醒")

        return {
            "status": "success",
            "reminders_sent": len(reminders_sent),
            "reminder_details": reminders_sent,
            "timestamp": now.isoformat(),
        }

    except Exception as e:
        logger.error(f"发送补正期限提醒失败: {str(e)}", exc_info=True)
        raise self.retry(exc=e, countdown=300)


@celery_app.task(name="app.tasks.evidence_tasks.withdraw_overdue_evidence", bind=True)
def withdraw_overdue_evidence(self, evidence_id: int):
    """手动触发单条证据的超期撤回"""
    logger.info(f"手动触发证据 {evidence_id} 的超期撤回检查")

    try:
        db = next(get_sync_db())

        result = db.execute(
            select(Evidence).where(Evidence.id == evidence_id)
        )
        evidence = result.scalar_one_or_none()

        if not evidence:
            return {
                "status": "error",
                "evidence_id": evidence_id,
                "reason": "证据不存在",
            }

        if evidence.status != EvidenceStatus.NEEDS_CORRECTION:
            return {
                "status": "error",
                "evidence_id": evidence_id,
                "reason": f"证据状态为 {evidence.status}，无需撤回",
            }

        now = datetime.utcnow()
        if not evidence.correction_deadline or evidence.correction_deadline > now:
            return {
                "status": "error",
                "evidence_id": evidence_id,
                "reason": "补正期限未到，暂不撤回",
            }

        evidence.status = EvidenceStatus.WITHDRAWN
        existing_meta = evidence.extra_data or {}
        existing_meta['withdraw_reason'] = f"手动触发撤回，补正期限已过（{evidence.correction_deadline}）"
        existing_meta['auto_withdrawn_at'] = now.isoformat()
        evidence.extra_data = existing_meta

        audit_log = EvidenceAuditLog(
            evidence_id=evidence.id,
            action="manual_withdraw",
            details={
                "reason": "手动触发撤回，补正期限已过",
                "deadline": evidence.correction_deadline.isoformat(),
                "withdrawn_at": now.isoformat(),
            },
        )
        db.add(audit_log)
        db.commit()

        logger.info(f"证据 {evidence_id} 已成功撤回")

        return {
            "status": "success",
            "evidence_id": evidence_id,
            "withdrawn_at": now.isoformat(),
        }

    except Exception as e:
        logger.error(f"撤回证据 {evidence_id} 失败: {str(e)}", exc_info=True)
        raise self.retry(exc=e, countdown=60)


@celery_app.task(name="app.tasks.evidence_tasks.validate_evidence_async", bind=True)
def validate_evidence_async(self, evidence_id: int):
    """异步验证证据（用于后台重新校验）"""
    logger.info(f"开始异步验证证据 {evidence_id}")

    try:
        db = next(get_sync_db())

        result = db.execute(
            select(Evidence).where(Evidence.id == evidence_id)
        )
        evidence = result.scalar_one_or_none()

        if not evidence:
            return {
                "status": "error",
                "evidence_id": evidence_id,
                "reason": "证据不存在",
            }

        service = EvidenceService(db)
        validation_result = asyncio.run(service.validate_evidence(evidence, None, None))

        evidence.format_valid = validation_result.format_valid
        evidence.completeness_valid = validation_result.completeness_valid
        evidence.compliance_valid = validation_result.compliance_valid
        evidence.overall_score = validation_result.overall_score
        evidence.validation_errors = [e.model_dump(mode='json') for e in validation_result.all_errors]

        db.commit()

        logger.info(
            f"证据 {evidence_id} 异步验证完成: "
            f"格式={'通过' if validation_result.format_valid else '不通过'}, "
            f"完整={'通过' if validation_result.completeness_valid else '不通过'}, "
            f"合规={'通过' if validation_result.compliance_valid else '不通过'}, "
            f"总分={validation_result.overall_score}"
        )

        return {
            "status": "success",
            "evidence_id": evidence_id,
            "validation_result": {
                "format_valid": validation_result.format_valid,
                "completeness_valid": validation_result.completeness_valid,
                "compliance_valid": validation_result.compliance_valid,
                "overall_valid": validation_result.overall_valid,
                "overall_score": validation_result.overall_score,
                "error_count": len(validation_result.all_errors),
            },
            "timestamp": datetime.utcnow().isoformat(),
        }

    except Exception as e:
        logger.error(f"异步验证证据 {evidence_id} 失败: {str(e)}", exc_info=True)
        raise self.retry(exc=e, countdown=120)
