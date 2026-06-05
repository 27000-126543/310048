from celery import Celery
from celery.schedules import crontab

from app.core.config import settings

celery_app = Celery(
    "court_system",
    broker=settings.CELERY_BROKER_URL,
    backend=settings.CELERY_RESULT_BACKEND,
    include=[
        "app.tasks.case_tasks",
        "app.tasks.evidence_tasks",
        "app.tasks.hearing_tasks",
        "app.tasks.judgment_tasks",
        "app.tasks.execution_tasks",
        "app.tasks.risk_tasks",
        "app.tasks.report_tasks",
        "app.tasks.notification_tasks",
    ]
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="Asia/Shanghai",
    enable_utc=True,
    task_track_started=True,
    task_time_limit=3600,
    task_soft_time_limit=1800,
    worker_prefetch_multiplier=1,
    worker_max_tasks_per_child=1000,
    result_expires=86400 * 7,
)

celery_app.conf.beat_schedule = {
    "generate-daily-quality-report": {
        "task": "app.tasks.report_tasks.generate_daily_report",
        "schedule": crontab(hour=settings.DAILY_REPORT_HOUR, minute=settings.DAILY_REPORT_MINUTE),
    },
    "generate-weekly-quality-report": {
        "task": "app.tasks.report_tasks.generate_weekly_report",
        "schedule": crontab(hour="1", minute="30", day_of_week="1"),
    },
    "generate-monthly-quality-report": {
        "task": "app.tasks.report_tasks.generate_monthly_report",
        "schedule": crontab(hour="2", minute="0", day_of_month="1"),
    },
    "generate-quarterly-quality-report": {
        "task": "app.tasks.report_tasks.generate_quarterly_report",
        "schedule": crontab(hour="2", minute="30", day_of_month="1", month_of_year="1,4,7,10"),
    },
    "generate-yearly-quality-report": {
        "task": "app.tasks.report_tasks.generate_yearly_report",
        "schedule": crontab(hour="3", minute="0", day_of_month="1", month_of_year="1"),
    },
    "update-daily-kpi-data": {
        "task": "app.tasks.report_tasks.update_kpi_data",
        "schedule": crontab(hour="4", minute="0"),
        "kwargs": {"period_type": "daily"},
    },
    "check-evidence-correction-deadlines": {
        "task": "app.tasks.evidence_tasks.check_correction_deadlines",
        "schedule": crontab(hour="*", minute="0"),
    },
    "check-execution-overdue": {
        "task": "app.tasks.execution_tasks.check_execution_overdue",
        "schedule": crontab(hour="6", minute="0"),
    },
    "monitor-judge-workload": {
        "task": "app.tasks.risk_tasks.monitor_judge_workload",
        "schedule": crontab(hour="8", minute="0"),
    },
    "monitor-appeal-reversal-rate": {
        "task": "app.tasks.risk_tasks.monitor_appeal_reversal_rate",
        "schedule": crontab(hour="9", minute="0", day_of_week="1"),
    },
    "send-hearing-reminders": {
        "task": "app.tasks.hearing_tasks.send_hearing_reminders",
        "schedule": crontab(hour="7", minute="0"),
    },
    "update-judge-performance": {
        "task": "app.tasks.risk_tasks.update_judge_performance",
        "schedule": crontab(hour="2", minute="0"),
    },
    "auto-generate-execution-tasks": {
        "task": "app.tasks.execution_tasks.auto_generate_execution_tasks",
        "schedule": crontab(hour="3", minute="0"),
    },
    "check-overdue-reminders": {
        "task": "app.tasks.notification_tasks.check_overdue_reminders",
        "schedule": crontab(hour="8", minute="0"),
    },
    "check-hearing-reminders": {
        "task": "app.tasks.notification_tasks.check_hearing_reminders",
        "schedule": crontab(hour="7", minute="30"),
    },
    "retry-failed-messages": {
        "task": "app.tasks.notification_tasks.retry_failed_messages",
        "schedule": crontab(minute="*/30"),
    },
    "clean-old-notifications": {
        "task": "app.tasks.notification_tasks.clean_old_notifications",
        "schedule": crontab(hour="1", minute="0", day_of_week="0"),
    },
}
