from datetime import datetime
from typing import Optional, Dict, Any, List
from fastapi import APIRouter, WebSocket, WebSocketDisconnect, Depends, Query, HTTPException, status
import json
import logging

from app.models.user import User
from app.websocket.manager import ws_manager

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/ws", tags=["websocket"])


def get_current_user():
    return User(id=1, username="test_user", full_name="测试用户", email="test@example.com")


@router.websocket("/notifications")
async def websocket_notifications(
    websocket: WebSocket,
    user_id: int = Query(..., description="用户ID")
):
    await ws_manager.connect(user_id, websocket)
    logger.info(f"WebSocket连接已建立: user_id={user_id}")

    try:
        await websocket.send_json({
            "type": "connected",
            "message": "连接成功",
            "user_id": user_id
        })

        while True:
            data = await websocket.receive_text()
            try:
                message = json.loads(data)
                message_type = message.get("type")

                if message_type == "ping":
                    await websocket.send_json({"type": "pong", "timestamp": message.get("timestamp")})

                elif message_type == "get_connection_count":
                    await websocket.send_json({
                        "type": "connection_count",
                        "count": ws_manager.connection_count
                    })

                else:
                    logger.warning(f"收到未知消息类型: type={message_type}, user_id={user_id}")

            except json.JSONDecodeError:
                logger.warning(f"收到无效JSON: data={data[:100]}, user_id={user_id}")
                continue

    except WebSocketDisconnect:
        logger.info(f"WebSocket连接已断开: user_id={user_id}")

    finally:
        ws_manager.disconnect(user_id, websocket)
        logger.info(f"WebSocket连接已清理: user_id={user_id}")


@router.get("/connection-count")
async def get_connection_count():
    return {"connection_count": ws_manager.connection_count}


@router.post("/broadcast", status_code=status.HTTP_202_ACCEPTED)
async def broadcast_message(
    message: Dict[str, Any],
    current_user: User = Depends(get_current_user)
):
    await ws_manager.broadcast(message)
    return {"status": "success", "message": "消息已广播"}


@router.post("/send/{user_id}", status_code=status.HTTP_202_ACCEPTED)
async def send_message_to_user(
    user_id: int,
    notification: Dict[str, Any],
    current_user: User = Depends(get_current_user)
):
    await ws_manager.send_notification(user_id, notification)
    return {"status": "success", "message": "消息已发送"}


async def notify_case_status_change(
    case_id: int,
    case_number: str,
    case_title: str,
    old_status: str,
    new_status: str,
    user_ids: List[int],
    changed_by: Optional[str] = None
):
    notification = {
        "type": "case_status_change",
        "case_id": case_id,
        "case_number": case_number,
        "case_title": case_title,
        "old_status": old_status,
        "new_status": new_status,
        "changed_by": changed_by,
        "timestamp": datetime.utcnow().isoformat()
    }

    for user_id in user_ids:
        await ws_manager.send_notification(user_id, notification)

    logger.info(f"案件状态变更WebSocket通知已发送: case_id={case_id}, recipients={len(user_ids)}")


async def notify_case_assigned(
    case_id: int,
    case_number: str,
    case_title: str,
    judge_id: int,
    judge_name: str,
    user_ids: List[int]
):
    notification = {
        "type": "case_assigned",
        "case_id": case_id,
        "case_number": case_number,
        "case_title": case_title,
        "judge_id": judge_id,
        "judge_name": judge_name,
        "timestamp": datetime.utcnow().isoformat()
    }

    for user_id in user_ids:
        await ws_manager.send_notification(user_id, notification)

    logger.info(f"案件分配WebSocket通知已发送: case_id={case_id}, recipients={len(user_ids)}")


async def notify_evidence_review(
    evidence_id: int,
    case_id: int,
    case_number: str,
    evidence_name: str,
    review_result: str,
    submitter_id: int
):
    notification = {
        "type": "evidence_review",
        "evidence_id": evidence_id,
        "case_id": case_id,
        "case_number": case_number,
        "evidence_name": evidence_name,
        "review_result": review_result,
        "timestamp": datetime.utcnow().isoformat()
    }

    await ws_manager.send_notification(submitter_id, notification)

    logger.info(f"证据审核WebSocket通知已发送: evidence_id={evidence_id}, submitter_id={submitter_id}")


async def notify_hearing_scheduled(
    hearing_id: int,
    case_id: int,
    case_number: str,
    case_title: str,
    hearing_type: str,
    start_time: str,
    courtroom: Optional[str] = None,
    user_ids: List[int] = None
):
    notification = {
        "type": "hearing_scheduled",
        "hearing_id": hearing_id,
        "case_id": case_id,
        "case_number": case_number,
        "case_title": case_title,
        "hearing_type": hearing_type,
        "start_time": start_time,
        "courtroom": courtroom,
        "timestamp": datetime.utcnow().isoformat()
    }

    for user_id in user_ids:
        await ws_manager.send_notification(user_id, notification)

    logger.info(f"庭审排期WebSocket通知已发送: hearing_id={hearing_id}, recipients={len(user_ids)}")


async def notify_overdue_reminder(
    case_id: int,
    case_number: str,
    case_title: str,
    deadline: str,
    days_overdue: int,
    user_ids: List[int]
):
    notification = {
        "type": "overdue_reminder",
        "case_id": case_id,
        "case_number": case_number,
        "case_title": case_title,
        "deadline": deadline,
        "days_overdue": days_overdue,
        "timestamp": datetime.utcnow().isoformat()
    }

    for user_id in user_ids:
        await ws_manager.send_notification(user_id, notification)

    logger.info(f"超期提醒WebSocket通知已发送: case_id={case_id}, recipients={len(user_ids)}")


async def notify_risk_alert(
    alert_id: int,
    alert_type: str,
    alert_level: str,
    title: str,
    message: str,
    case_id: Optional[int] = None,
    case_number: Optional[str] = None,
    user_ids: List[int] = None
):
    notification = {
        "type": "risk_alert",
        "alert_id": alert_id,
        "alert_type": alert_type,
        "alert_level": alert_level,
        "title": title,
        "message": message,
        "case_id": case_id,
        "case_number": case_number,
        "timestamp": datetime.utcnow().isoformat()
    }

    for user_id in user_ids:
        await ws_manager.send_notification(user_id, notification)

    logger.info(f"风险预警WebSocket通知已发送: alert_id={alert_id}, recipients={len(user_ids)}")


async def notify_hearing_reminder(
    hearing_id: int,
    case_id: int,
    case_number: str,
    case_title: str,
    hearing_type: str,
    start_time: str,
    courtroom: Optional[str] = None,
    user_ids: List[int] = None
):
    notification = {
        "type": "hearing_reminder",
        "hearing_id": hearing_id,
        "case_id": case_id,
        "case_number": case_number,
        "case_title": case_title,
        "hearing_type": hearing_type,
        "start_time": start_time,
        "courtroom": courtroom,
        "timestamp": datetime.utcnow().isoformat()
    }

    for user_id in user_ids:
        await ws_manager.send_notification(user_id, notification)

    logger.info(f"庭审提醒WebSocket通知已发送: hearing_id={hearing_id}, recipients={len(user_ids)}")
