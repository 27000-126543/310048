#!/usr/bin/env python3
"""
系统初始化数据脚本
运行方式: python -m app.scripts.init_data
"""
import asyncio
import sys
from datetime import datetime

sys.path.insert(0, '/Users/mac/Desktop/6.4项目/310048')

from app.core.database import AsyncSessionLocal
from app.core.security import get_password_hash
from app.models.user import Role, RolePermission, Department, Judge, User, UserRole, JudgePerformance
from app.models.case import Case, CaseStatusHistory, RelatedCase, CalendarEvent, RiskAlert
from app.models.evidence import Evidence, EvidenceAuditLog, EvidenceTemplate
from app.models.hearing import Hearing, Courtroom, CourtroomBooking, HearingNegotiation, CourtRecord, CourtRecordReviewLog
from app.models.judgment import Judgment, JudgmentQualityReview, LegalReference, CasePrecedent
from app.models.execution import ExecutionTask, PropertyClue, ExecutionAction, ExecutionStatusHistory
from app.models.report import QualityReport, ReportExport, KPI, KPIData
from app.models.notification import Notification, PushSubscription, NotificationTemplate, MessageQueue


DEFAULT_ROLES = [
    {
        "name": "admin",
        "display_name": "系统管理员",
        "description": "拥有系统所有权限",
        "permissions": [
            "user:view", "user:create", "user:edit", "user:delete",
            "judge:view", "judge:create", "judge:edit", "judge:delete", "judge:load",
            "role:view", "role:create", "role:edit", "role:delete", "role:assign",
            "department:view", "department:create", "department:edit", "department:delete",
            "case:view", "case:create", "case:edit", "case:delete", "case:assign", "case:file",
            "evidence:view", "evidence:submit", "evidence:review", "evidence:delete",
            "hearing:view", "hearing:create", "hearing:edit", "hearing:delete", "hearing:schedule",
            "courtroom:view", "courtroom:create", "courtroom:edit", "courtroom:delete", "courtroom:book",
            "court_record:view", "court_record:create", "court_record:edit", "court_record:review",
            "judgment:view", "judgment:create", "judgment:edit", "judgment:delete", "judgment:review",
            "execution:view", "execution:create", "execution:edit", "execution:assign", "execution:supervise",
            "risk:view", "risk:manage", "risk:alert",
            "report:view", "report:create", "report:export",
            "notification:view", "notification:send", "notification:manage",
            "system:config", "system:log",
        ]
    },
    {
        "name": "court_leader",
        "display_name": "院领导",
        "description": "院领导，可审核高风险案件、查看全院数据",
        "permissions": [
            "user:view", "judge:view", "judge:load",
            "role:view", "department:view",
            "case:view", "case:assign",
            "evidence:view",
            "hearing:view",
            "courtroom:view",
            "court_record:view",
            "judgment:view", "judgment:review",
            "execution:view", "execution:supervise",
            "risk:view", "risk:manage", "risk:alert",
            "report:view", "report:export",
            "notification:view", "notification:send",
        ]
    },
    {
        "name": "chief_judge",
        "display_name": "庭长",
        "description": "庭长，可管理本庭法官和案件",
        "permissions": [
            "user:view",
            "judge:view", "judge:load",
            "department:view",
            "case:view", "case:file", "case:assign",
            "evidence:view", "evidence:review",
            "hearing:view", "hearing:schedule",
            "courtroom:view", "courtroom:book",
            "court_record:view",
            "judgment:view", "judgment:create", "judgment:review",
            "execution:view",
            "risk:view",
            "report:view",
            "notification:view",
        ]
    },
    {
        "name": "judge",
        "display_name": "法官",
        "description": "法官，办理案件",
        "permissions": [
            "user:view",
            "judge:view",
            "case:view", "case:file",
            "evidence:view", "evidence:submit", "evidence:review",
            "hearing:view",
            "courtroom:view",
            "court_record:view", "court_record:create", "court_record:edit", "court_record:review",
            "judgment:view", "judgment:create", "judgment:edit",
            "execution:view",
            "report:view",
            "notification:view",
        ]
    },
    {
        "name": "clerk",
        "display_name": "书记员",
        "description": "书记员，协助法官办理案件",
        "permissions": [
            "case:view",
            "evidence:view", "evidence:submit",
            "hearing:view",
            "courtroom:view",
            "court_record:view", "court_record:create", "court_record:edit",
            "judgment:view",
            "notification:view",
        ]
    },
    {
        "name": "execution_judge",
        "display_name": "执行法官",
        "description": "执行法官，负责案件执行",
        "permissions": [
            "case:view",
            "execution:view", "execution:create", "execution:edit",
            "notification:view",
        ]
    },
    {
        "name": "execution_chief",
        "display_name": "执行局长",
        "description": "执行局长，督办超期执行案件",
        "permissions": [
            "case:view",
            "execution:view", "execution:edit", "execution:assign", "execution:supervise",
            "report:view", "report:export",
            "notification:view", "notification:send",
        ]
    },
    {
        "name": "lawyer",
        "display_name": "律师",
        "description": "律师，可提交证据、查看案件状态",
        "permissions": [
            "case:view",
            "evidence:view", "evidence:submit",
            "hearing:view",
            "notification:view",
        ]
    },
    {
        "name": "party",
        "display_name": "当事人",
        "description": "当事人，可查看自己的案件状态",
        "permissions": [
            "case:view",
            "notification:view",
        ]
    },
]

DEFAULT_DEPARTMENTS = [
    {"name": "立案庭", "code": "LT", "description": "负责案件立案审查"},
    {"name": "民事审判第一庭", "code": "MSYT", "description": "负责审理一般民事案件"},
    {"name": "民事审判第二庭", "code": "MSET", "description": "负责审理商事案件"},
    {"name": "刑事审判第一庭", "code": "XSYT", "description": "负责审理一般刑事案件"},
    {"name": "刑事审判第二庭", "code": "XSET", "description": "负责审理重大刑事案件"},
    {"name": "行政审判庭", "code": "XT", "description": "负责审理行政案件"},
    {"name": "知识产权审判庭", "code": "ZST", "description": "负责审理知识产权案件"},
    {"name": "执行局", "code": "ZXJ", "description": "负责案件执行"},
    {"name": "审判监督庭", "code": "SJT", "description": "负责审判监督"},
    {"name": "研究室", "code": "YJS", "description": "负责司法研究"},
]

DEFAULT_JUDGES = [
    {"employee_number": "FY001", "position": "院长", "rank": "二级高级法官",
     "specialties": ["civil", "criminal", "administrative"], "case_types": ["civil", "criminal"],
     "max_load": 20, "allocation_weight": 0.8},
    {"employee_number": "FY002", "position": "副院长", "rank": "三级高级法官",
     "specialties": ["civil", "commercial"], "case_types": ["civil", "commercial"],
     "max_load": 25, "allocation_weight": 0.9},
    {"employee_number": "FY003", "position": "民一庭庭长", "rank": "四级高级法官",
     "specialties": ["civil", "marriage_family", "property"], "case_types": ["civil", "marriage_family", "property"],
     "max_load": 30, "allocation_weight": 1.0},
    {"employee_number": "FY004", "position": "民一庭法官", "rank": "一级法官",
     "specialties": ["marriage_family", "labor"], "case_types": ["marriage_family", "labor"],
     "max_load": 35, "allocation_weight": 1.0},
    {"employee_number": "FY005", "position": "民一庭法官", "rank": "二级法官",
     "specialties": ["property", "tort"], "case_types": ["property", "tort"],
     "max_load": 35, "allocation_weight": 1.0},
    {"employee_number": "FY006", "position": "民二庭庭长", "rank": "四级高级法官",
     "specialties": ["commercial", "contract", "intellectual_property"], "case_types": ["commercial", "contract", "intellectual_property"],
     "max_load": 30, "allocation_weight": 1.0},
    {"employee_number": "FY007", "position": "民二庭法官", "rank": "一级法官",
     "specialties": ["contract", "commercial"], "case_types": ["contract", "commercial"],
     "max_load": 35, "allocation_weight": 1.1},
    {"employee_number": "FY008", "position": "刑一庭庭长", "rank": "四级高级法官",
     "specialties": ["criminal"], "case_types": ["criminal"],
     "max_load": 25, "allocation_weight": 1.0},
    {"employee_number": "FY009", "position": "刑一庭法官", "rank": "一级法官",
     "specialties": ["criminal"], "case_types": ["criminal"],
     "max_load": 30, "allocation_weight": 1.0},
    {"employee_number": "FY010", "position": "行政庭庭长", "rank": "四级高级法官",
     "specialties": ["administrative"], "case_types": ["administrative"],
     "max_load": 25, "allocation_weight": 1.0},
    {"employee_number": "FY011", "position": "知产庭法官", "rank": "一级法官",
     "specialties": ["intellectual_property"], "case_types": ["intellectual_property"],
     "max_load": 20, "allocation_weight": 1.2},
    {"employee_number": "FY012", "position": "执行局局长", "rank": "四级高级法官",
     "specialties": ["civil", "commercial"], "case_types": ["civil", "commercial"],
     "max_load": 15, "allocation_weight": 1.0},
    {"employee_number": "FY013", "position": "执行法官", "rank": "二级法官",
     "specialties": ["civil", "commercial"], "case_types": ["civil", "commercial"],
     "max_load": 25, "allocation_weight": 1.0},
    {"employee_number": "FY014", "position": "执行法官", "rank": "二级法官",
     "specialties": ["property", "contract"], "case_types": ["property", "contract"],
     "max_load": 25, "allocation_weight": 1.0},
    {"employee_number": "FY015", "position": "执行法官", "rank": "三级法官",
     "specialties": ["civil", "tort"], "case_types": ["civil", "tort"],
     "max_load": 30, "allocation_weight": 1.1},
]

DEFAULT_COURTROOMS = [
    {"name": "第一法庭", "code": "FT01", "building": "A座", "floor": "3层", "capacity": 50,
     "has_recording": True, "has_live_broadcast": True, "has_video_conference": True},
    {"name": "第二法庭", "code": "FT02", "building": "A座", "floor": "3层", "capacity": 40,
     "has_recording": True, "has_live_broadcast": False, "has_video_conference": True},
    {"name": "第三法庭", "code": "FT03", "building": "A座", "floor": "3层", "capacity": 30,
     "has_recording": True, "has_live_broadcast": False, "has_video_conference": False},
    {"name": "第四法庭", "code": "FT04", "building": "A座", "floor": "4层", "capacity": 60,
     "has_recording": True, "has_live_broadcast": True, "has_video_conference": True},
    {"name": "第五法庭", "code": "FT05", "building": "A座", "floor": "4层", "capacity": 30,
     "has_recording": True, "has_live_broadcast": False, "has_video_conference": True},
    {"name": "少年法庭", "code": "FT06", "building": "B座", "floor": "2层", "capacity": 20,
     "has_recording": True, "has_live_broadcast": False, "has_video_conference": False},
    {"name": "执行听证室", "code": "FT07", "building": "B座", "floor": "1层", "capacity": 15,
     "has_recording": True, "has_live_broadcast": False, "has_video_conference": True},
    {"name": "调解室1", "code": "TJ01", "building": "B座", "floor": "1层", "capacity": 10,
     "has_recording": True, "has_live_broadcast": False, "has_video_conference": False},
    {"name": "调解室2", "code": "TJ02", "building": "B座", "floor": "1层", "capacity": 10,
     "has_recording": True, "has_live_broadcast": False, "has_video_conference": False},
    {"name": "远程庭审室", "code": "YT01", "building": "C座", "floor": "2层", "capacity": 25,
     "has_recording": True, "has_live_broadcast": True, "has_video_conference": True},
]

DEFAULT_LEGAL_REFERENCES = [
    {"reference_type": "law", "title": "中华人民共和国民法典", "reference_number": "主席令第45号",
     "issuing_authority": "全国人民代表大会", "issue_date": "2020-05-28", "effective_date": "2021-01-01",
     "is_valid": True, "status": "effective", "category": "民事", "subcategory": "综合",
     "keywords": ["民法典", "民法总则", "物权", "合同", "人格权", "婚姻家庭", "继承", "侵权责任"]},
    {"reference_type": "law", "title": "中华人民共和国民事诉讼法", "reference_number": "主席令第106号",
     "issuing_authority": "全国人民代表大会常务委员会", "issue_date": "2023-09-01", "effective_date": "2024-01-01",
     "is_valid": True, "status": "effective", "category": "民事", "subcategory": "诉讼程序",
     "keywords": ["民事诉讼", "管辖", "审判", "执行"]},
    {"reference_type": "law", "title": "中华人民共和国刑法", "reference_number": "主席令第83号",
     "issuing_authority": "全国人民代表大会", "issue_date": "2020-12-26", "effective_date": "2021-03-01",
     "is_valid": True, "status": "effective", "category": "刑事", "subcategory": "综合",
     "keywords": ["刑法", "犯罪", "刑罚"]},
    {"reference_type": "law", "title": "中华人民共和国刑事诉讼法", "reference_number": "主席令第10号",
     "issuing_authority": "全国人民代表大会", "issue_date": "2018-10-26", "effective_date": "2018-10-26",
     "is_valid": True, "status": "effective", "category": "刑事", "subcategory": "诉讼程序",
     "keywords": ["刑事诉讼", "管辖", "侦查", "起诉", "审判", "执行"]},
    {"reference_type": "law", "title": "中华人民共和国行政诉讼法", "reference_number": "主席令第16号",
     "issuing_authority": "全国人民代表大会常务委员会", "issue_date": "2017-06-27", "effective_date": "2017-07-01",
     "is_valid": True, "status": "effective", "category": "行政", "subcategory": "诉讼程序",
     "keywords": ["行政诉讼", "受案范围", "管辖", "诉讼程序"]},
]

DEFAULT_KPIS = [
    {"kpi_code": "CLOSURE_RATE", "name": "结案率", "description": "已结案件占全部案件的比例",
     "category": "efficiency", "calculation_formula": "已结案件数 / (已结案件数 + 未结案件数) * 100",
     "unit": "%", "target_value": 90.0, "warning_threshold": 70.0, "data_source": "cases表"},
    {"kpi_code": "WITHIN_LIMIT_RATE", "name": "审限内结案率", "description": "在法定审限内结案的比例",
     "category": "efficiency", "calculation_formula": "审限内结案数 / 结案总数 * 100",
     "unit": "%", "target_value": 95.0, "warning_threshold": 85.0, "data_source": "cases表"},
    {"kpi_code": "AVERAGE_CLOSURE_DAYS", "name": "平均审理天数", "description": "案件从立案到结案的平均天数",
     "category": "efficiency", "calculation_formula": "所有结案审理天数之和 / 结案总数",
     "unit": "天", "target_value": 60.0, "warning_threshold": 90.0, "data_source": "cases表"},
    {"kpi_code": "MEDIATION_RATE", "name": "调解率", "description": "调解结案占全部结案的比例",
     "category": "effect", "calculation_formula": "调解结案数 / 结案总数 * 100",
     "unit": "%", "target_value": 40.0, "warning_threshold": 20.0, "data_source": "cases表"},
    {"kpi_code": "APPEAL_RATE", "name": "上诉率", "description": "上诉案件占一审结案的比例",
     "category": "quality", "calculation_formula": "上诉案件数 / 一审结案数 * 100",
     "unit": "%", "target_value": 15.0, "warning_threshold": 30.0, "data_source": "cases表"},
    {"kpi_code": "APPEAL_REVERSAL_RATE", "name": "上诉改判率", "description": "上诉改判案件占上诉案件的比例",
     "category": "quality", "calculation_formula": "改判案件数 / 上诉结案数 * 100",
     "unit": "%", "target_value": 10.0, "warning_threshold": 20.0, "data_source": "cases表"},
    {"kpi_code": "EXECUTION_COMPLETION_RATE", "name": "执行完成率", "description": "执行完毕案件占执行案件的比例",
     "category": "effect", "calculation_formula": "执行完毕案件数 / 执行结案数 * 100",
     "unit": "%", "target_value": 85.0, "warning_threshold": 60.0, "data_source": "execution_tasks表"},
    {"kpi_code": "CASE_BACKLOG_RATIO", "name": "案件积压率", "description": "法官个人积压率与部门平均的比值",
     "category": "efficiency", "calculation_formula": "法官个人积压率 / 部门平均积压率",
     "unit": "倍", "target_value": 1.0, "warning_threshold": 1.5, "data_source": "cases表 + judges表"},
]

DEFAULT_NOTIFICATION_TEMPLATES = [
    {"template_code": "CASE_STATUS_CHANGE", "notification_type": "case_status", "channel": "in_app",
     "title_template": "案件【{{case_number}}】状态变更通知",
     "content_template": "您的案件【{{case_number}}】{{case_title}}的状态已从{{old_status}}变更为{{new_status}}。\n变更人：{{changed_by}}\n变更时间：{{changed_at}}\n备注：{{remarks}}",
     "variables": ["case_id", "case_number", "case_title", "old_status", "new_status", "changed_by", "changed_at", "remarks"],
     "priority": "normal", "enabled_channels": ["in_app", "websocket", "sms", "email"]},
    {"template_code": "CASE_ASSIGNED", "notification_type": "case_assigned", "channel": "in_app",
     "title_template": "案件【{{case_number}}】已分配承办人",
     "content_template": "案件【{{case_number}}】{{case_title}}已分配给法官{{judge_name}}办理。\n案号：{{case_number}}\n承办人：{{judge_name}}\n分配时间：{{assigned_at}}\n预估审理周期：{{estimated_days}}天",
     "variables": ["case_id", "case_number", "case_title", "judge_id", "judge_name", "assigned_at", "estimated_days"],
     "priority": "high", "enabled_channels": ["in_app", "websocket", "sms", "email", "push"]},
    {"template_code": "EVIDENCE_ACCEPTED", "notification_type": "evidence_review", "channel": "in_app",
     "title_template": "证据【{{evidence_title}}】已通过审核",
     "content_template": "您提交的证据【{{evidence_title}}】已通过审核。\n证据编号：{{submission_number}}\n审核时间：{{reviewed_at}}",
     "variables": ["evidence_id", "case_id", "case_number", "evidence_title", "submission_number", "reviewed_by", "reviewed_at"],
     "priority": "normal", "enabled_channels": ["in_app", "websocket", "email"]},
    {"template_code": "EVIDENCE_REJECTED", "notification_type": "evidence_rejected", "channel": "in_app",
     "title_template": "证据【{{evidence_title}}】审核未通过，请补正",
     "content_template": "您提交的证据【{{evidence_title}}】审核未通过，请按以下要求补正：\n\n{{correction_requirements}}\n\n补正期限：{{correction_deadline}}\n证据编号：{{submission_number}}",
     "variables": ["evidence_id", "case_id", "case_number", "evidence_title", "submission_number", "correction_requirements", "correction_deadline", "reviewed_by"],
     "priority": "high", "enabled_channels": ["in_app", "websocket", "sms", "email"]},
    {"template_code": "HEARING_SCHEDULED", "notification_type": "hearing_scheduled", "channel": "in_app",
     "title_template": "案件【{{case_number}}】开庭通知",
     "content_template": "案件【{{case_number}}】{{case_title}}已安排开庭。\n\n开庭时间：{{hearing_time}}\n开庭地点：{{courtroom}}\n案号：{{case_number}}\n承办法官：{{judge_name}}\n\n请准时参加。",
     "variables": ["case_id", "case_number", "case_title", "hearing_id", "hearing_time", "courtroom", "judge_name"],
     "priority": "high", "enabled_channels": ["in_app", "websocket", "sms", "email", "push"]},
    {"template_code": "HEARING_REMINDER", "notification_type": "hearing_reminder", "channel": "in_app",
     "title_template": "【提醒】明天有案件【{{case_number}}】开庭",
     "content_template": "提醒：您明天有案件开庭。\n\n开庭时间：{{hearing_time}}\n开庭地点：{{courtroom}}\n案号：{{case_number}}\n案件名称：{{case_title}}",
     "variables": ["case_id", "case_number", "case_title", "hearing_id", "hearing_time", "courtroom"],
     "priority": "urgent", "enabled_channels": ["in_app", "websocket", "sms", "push"]},
    {"template_code": "HEARING_CONFLICT", "notification_type": "hearing_conflict", "channel": "in_app",
     "title_template": "庭审排期冲突提醒",
     "content_template": "检测到庭审排期存在冲突。\n\n案件：{{case_number}} {{case_title}}\n原排期时间：{{original_time}}\n冲突人员：{{conflicting_persons}}\n\n请协调排期时间，或在以下推荐时间中选择：\n{{recommended_times}}",
     "variables": ["case_id", "case_number", "case_title", "hearing_id", "original_time", "conflicting_persons", "recommended_times"],
     "priority": "high", "enabled_channels": ["in_app", "websocket", "email"]},
    {"template_code": "COURT_RECORD_REVIEW", "notification_type": "court_record_review", "channel": "in_app",
     "title_template": "庭审笔录【{{case_number}}】需要复核",
     "content_template": "庭审记录【{{case_number}}】的语音转文字与人工笔录存在{{difference_count}}处差异，需要您进行复核。\n\n关键差异类型：\n{{key_differences}}\n\n请及时登录系统进行复核。",
     "variables": ["case_id", "case_number", "hearing_id", "record_id", "difference_count", "key_differences"],
     "priority": "high", "enabled_channels": ["in_app", "websocket"]},
    {"template_code": "JUDGMENT_DEVIATION", "notification_type": "judgment_deviation", "channel": "in_app",
     "title_template": "判决书【{{case_number}}】与类案判决偏差过大",
     "content_template": "判决书【{{case_number}}】{{case_title}}与同类案件判决方向偏差超过{{deviation_threshold}}%，需要资深法官复审。\n\n偏差分数：{{deviation_score}}\n类似案件：\n{{similar_cases}}\n\n请及时安排资深法官进行复审。",
     "variables": ["case_id", "case_number", "case_title", "judgment_id", "deviation_score", "deviation_threshold", "similar_cases"],
     "priority": "high", "enabled_channels": ["in_app", "websocket", "email"]},
    {"template_code": "EXECUTION_OVERDUE", "notification_type": "execution_overdue", "channel": "in_app",
     "title_template": "【紧急】执行案件【{{case_number}}】超期{{overdue_days}}天",
     "content_template": "执行案件【{{case_number}}】已超期{{overdue_days}}天，已自动升级至执行局长督办。\n\n申请执行人：{{applicant}}\n被执行人：{{respondent}}\n执行标的：{{judgment_amount}}元\n已执行：{{executed_amount}}元\n剩余：{{remaining_amount}}元\n\n请执行局长督办处理。",
     "variables": ["case_id", "case_number", "execution_id", "applicant", "respondent", "judgment_amount", "executed_amount", "remaining_amount", "overdue_days", "deadline"],
     "priority": "urgent", "enabled_channels": ["in_app", "websocket", "sms", "email"]},
    {"template_code": "RISK_ALERT", "notification_type": "risk_alert", "channel": "in_app",
     "title_template": "【风险预警】{{alert_title}}",
     "content_template": "系统检测到风险预警：\n\n预警类型：{{alert_type}}\n预警级别：{{alert_level}}\n预警内容：{{message}}\n\n涉及法官：{{judge_name}}\n预警详情：\n{{alert_data}}\n\n建议处理：\n{{suggestions}}",
     "variables": ["alert_id", "alert_type", "alert_level", "alert_title", "message", "case_id", "judge_id", "judge_name", "department_id", "alert_data", "suggestions", "threshold_value", "actual_value"],
     "priority": "high", "enabled_channels": ["in_app", "websocket", "email"]},
    {"template_code": "DEADLINE_REMINDER", "notification_type": "deadline_reminder", "channel": "in_app",
     "title_template": "【期限提醒】案件【{{case_number}}】还有{{remaining_days}}天到期",
     "content_template": "案件【{{case_number}}】{{case_title}}还有{{remaining_days}}天到期，请及时处理。\n\n案号：{{case_number}}\n案由：{{case_type}}\n承办人：{{judge_name}}\n立案日期：{{filing_date}}\n审限到期日：{{deadline}}",
     "variables": ["case_id", "case_number", "case_title", "case_type", "judge_name", "filing_date", "deadline", "remaining_days"],
     "priority": "high", "enabled_channels": ["in_app", "websocket", "sms"]},
    {"template_code": "EVIDENCE_EXPIRED", "notification_type": "evidence_rejected", "channel": "in_app",
     "title_template": "证据【{{evidence_title}}】已超期未补正，自动撤回",
     "content_template": "您提交的证据【{{evidence_title}}】因超期未补正，已被自动撤回。\n\n证据编号：{{submission_number}}\n补正期限：{{correction_deadline}}\n\n如需重新提交，请登录系统操作。",
     "variables": ["evidence_id", "case_id", "case_number", "evidence_title", "submission_number", "correction_deadline"],
     "priority": "normal", "enabled_channels": ["in_app", "websocket", "email"]},
]

DEFAULT_USERS = [
    {"username": "admin", "email": "admin@court.gov.cn", "phone": "13800138001",
     "password": "admin123", "full_name": "系统管理员", "id_card": "110101198001010001",
     "role": "admin"},
    {"username": "leader1", "email": "leader1@court.gov.cn", "phone": "13800138002",
     "password": "leader123", "full_name": "张三", "id_card": "110101197001010001",
     "role": "court_leader", "judge_index": 0},
    {"username": "leader2", "email": "leader2@court.gov.cn", "phone": "13800138003",
     "password": "leader123", "full_name": "李四", "id_card": "110101197201010001",
     "role": "court_leader", "judge_index": 1},
    {"username": "judge1", "email": "judge1@court.gov.cn", "phone": "13800138004",
     "password": "judge123", "full_name": "王五", "id_card": "110101198002010001",
     "role": "judge", "judge_index": 2, "dept_index": 2},
    {"username": "judge2", "email": "judge2@court.gov.cn", "phone": "13800138005",
     "password": "judge123", "full_name": "赵六", "id_card": "110101198503010001",
     "role": "judge", "judge_index": 3, "dept_index": 2},
    {"username": "judge3", "email": "judge3@court.gov.cn", "phone": "13800138006",
     "password": "judge123", "full_name": "钱七", "id_card": "110101198604010001",
     "role": "judge", "judge_index": 4, "dept_index": 2},
    {"username": "judge4", "email": "judge4@court.gov.cn", "phone": "13800138007",
     "password": "judge123", "full_name": "孙八", "id_card": "110101197805010001",
     "role": "chief_judge", "judge_index": 5, "dept_index": 3},
    {"username": "judge5", "email": "judge5@court.gov.cn", "phone": "13800138008",
     "password": "judge123", "full_name": "周九", "id_card": "110101198206010001",
     "role": "judge", "judge_index": 6, "dept_index": 3},
    {"username": "judge6", "email": "judge6@court.gov.cn", "phone": "13800138009",
     "password": "judge123", "full_name": "吴十", "id_card": "110101197507010001",
     "role": "chief_judge", "judge_index": 7, "dept_index": 4},
    {"username": "judge7", "email": "judge7@court.gov.cn", "phone": "13800138010",
     "password": "judge123", "full_name": "郑十一", "id_card": "110101198808010001",
     "role": "judge", "judge_index": 8, "dept_index": 4},
    {"username": "judge8", "email": "judge8@court.gov.cn", "phone": "13800138011",
     "password": "judge123", "full_name": "王十二", "id_card": "110101197209010001",
     "role": "chief_judge", "judge_index": 9, "dept_index": 5},
    {"username": "judge9", "email": "judge9@court.gov.cn", "phone": "13800138012",
     "password": "judge123", "full_name": "李十三", "id_card": "110101199010010001",
     "role": "judge", "judge_index": 10, "dept_index": 6},
    {"username": "exe_chief", "email": "exe_chief@court.gov.cn", "phone": "13800138013",
     "password": "exec123", "full_name": "张局长", "id_card": "110101197011010001",
     "role": "execution_chief", "judge_index": 11, "dept_index": 7},
    {"username": "exe_judge1", "email": "exe_judge1@court.gov.cn", "phone": "13800138014",
     "password": "exec123", "full_name": "刘执行", "id_card": "110101198512010001",
     "role": "execution_judge", "judge_index": 12, "dept_index": 7},
    {"username": "exe_judge2", "email": "exe_judge2@court.gov.cn", "phone": "13800138015",
     "password": "exec123", "full_name": "陈执行", "id_card": "110101198601010001",
     "role": "execution_judge", "judge_index": 13, "dept_index": 7},
    {"username": "exe_judge3", "email": "exe_judge3@court.gov.cn", "phone": "13800138016",
     "password": "exec123", "full_name": "杨执行", "id_card": "110101199002010001",
     "role": "execution_judge", "judge_index": 14, "dept_index": 7},
    {"username": "clerk1", "email": "clerk1@court.gov.cn", "phone": "13800138017",
     "password": "clerk123", "full_name": "黄书记员", "id_card": "110101199503010001",
     "role": "clerk"},
    {"username": "lawyer1", "email": "lawyer1@example.com", "phone": "13900139001",
     "password": "lawyer123", "full_name": "金律师", "id_card": "110101198004010001",
     "role": "lawyer"},
    {"username": "party1", "email": "party1@example.com", "phone": "13700137001",
     "password": "party123", "full_name": "原告甲", "id_card": "110101199005010001",
     "role": "party"},
    {"username": "party2", "email": "party2@example.com", "phone": "13700137002",
     "password": "party123", "full_name": "被告乙", "id_card": "110101198506010001",
     "role": "party"},
]


async def init_roles(db):
    print("初始化角色...")
    for role_data in DEFAULT_ROLES:
        permissions = role_data.pop("permissions", [])
        role = Role(**role_data)
        db.add(role)
        await db.flush()
        
        for perm in permissions:
            db.add(RolePermission(role_id=role.id, permission=perm))
    
    print(f"已创建 {len(DEFAULT_ROLES)} 个角色")


async def init_departments(db):
    print("初始化部门...")
    departments = []
    for dept_data in DEFAULT_DEPARTMENTS:
        dept = Department(**dept_data)
        db.add(dept)
        departments.append(dept)
    
    await db.flush()
    print(f"已创建 {len(departments)} 个部门")
    return departments


async def init_courtrooms(db):
    print("初始化法庭...")
    for room_data in DEFAULT_COURTROOMS:
        room = Courtroom(**room_data)
        db.add(room)
    
    print(f"已创建 {len(DEFAULT_COURTROOMS)} 个法庭")


async def init_legal_references(db):
    print("初始化法律法规...")
    from datetime import date
    for law_data in DEFAULT_LEGAL_REFERENCES:
        law_data["issue_date"] = date.fromisoformat(law_data["issue_date"])
        law_data["effective_date"] = date.fromisoformat(law_data["effective_date"])
        if "expiry_date" in law_data and law_data["expiry_date"]:
            law_data["expiry_date"] = date.fromisoformat(law_data["expiry_date"])
        law = LegalReference(**law_data)
        db.add(law)
    
    print(f"已创建 {len(DEFAULT_LEGAL_REFERENCES)} 个法律法规")


async def init_kpis(db):
    print("初始化KPI...")
    for kpi_data in DEFAULT_KPIS:
        kpi = KPI(**kpi_data)
        db.add(kpi)
    
    print(f"已创建 {len(DEFAULT_KPIS)} 个KPI")


async def init_notification_templates(db):
    print("初始化通知模板...")
    for template_data in DEFAULT_NOTIFICATION_TEMPLATES:
        template = NotificationTemplate(**template_data)
        db.add(template)
    
    print(f"已创建 {len(DEFAULT_NOTIFICATION_TEMPLATES)} 个通知模板")


async def init_users(db, departments):
    print("初始化用户、法官和角色分配...")
    
    role_map = {}
    from sqlalchemy import select
    result = await db.execute(select(Role))
    for role in result.scalars().all():
        role_map[role.name] = role.id
    
    judge_profiles = []
    
    for i, user_data in enumerate(DEFAULT_USERS):
        role_name = user_data.pop("role")
        password = user_data.pop("password")
        judge_index = user_data.pop("judge_index", None)
        dept_index = user_data.pop("dept_index", None)
        
        user = User(
            **user_data,
            hashed_password=get_password_hash(password),
            is_verified=True,
        )
        db.add(user)
        await db.flush()
        
        db.add(UserRole(
            user_id=user.id,
            role_id=role_map[role_name],
        ))
        
        if judge_index is not None and judge_index < len(DEFAULT_JUDGES):
            judge_data = DEFAULT_JUDGES[judge_index].copy()
            if dept_index is None:
                dept_index = 2 if "民事" in judge_data["position"] else 4
            dept_id = departments[dept_index].id if dept_index < len(departments) else departments[0].id
            
            judge = Judge(
                user_id=user.id,
                department_id=dept_id,
                **judge_data
            )
            db.add(judge)
            judge_profiles.append(judge)
    
    await db.flush()
    print(f"已创建 {len(DEFAULT_USERS)} 个用户，{len(judge_profiles)} 个法官")


async def main():
    print("=" * 60)
    print("法院案件管理系统 - 数据初始化脚本")
    print("=" * 60)
    print()
    
    async with AsyncSessionLocal() as db:
        try:
            await init_roles(db)
            departments = await init_departments(db)
            await init_courtrooms(db)
            await init_legal_references(db)
            await init_kpis(db)
            await init_notification_templates(db)
            await init_users(db, departments)
            
            await db.commit()
            print()
            print("=" * 60)
            print("✅ 数据初始化完成！")
            print("=" * 60)
            print()
            print("默认账号：")
            print("  系统管理员: admin / admin123")
            print("  院领导: leader1 / leader123")
            print("  法官: judge1 / judge123")
            print("  执行局长: exe_chief / exec123")
            print("  书记员: clerk1 / clerk123")
            print("  律师: lawyer1 / lawyer123")
            print("  当事人: party1 / party123")
            
        except Exception as e:
            await db.rollback()
            print(f"\n❌ 初始化失败: {e}")
            import traceback
            traceback.print_exc()
            raise


if __name__ == "__main__":
    asyncio.run(main())
