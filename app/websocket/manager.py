import json
import asyncio
from typing import Dict, Set, Optional
from fastapi import WebSocket, WebSocketDisconnect
import redis.asyncio as redis

from app.core.config import settings


class WebSocketManager:
    def __init__(self):
        self.active_connections: Dict[int, Set[WebSocket]] = {}
        self.redis_client: Optional[redis.Redis] = None
        self.pubsub_task: Optional[asyncio.Task] = None

    @property
    def connection_count(self) -> int:
        return sum(len(conns) for conns in self.active_connections.values())

    async def startup(self):
        self.redis_client = redis.from_url(settings.REDIS_URL, encoding="utf-8", decode_responses=True)
        self.pubsub_task = asyncio.create_task(self._subscribe_to_notifications())

    async def shutdown(self):
        if self.pubsub_task:
            self.pubsub_task.cancel()
            try:
                await self.pubsub_task
            except asyncio.CancelledError:
                pass
        
        for user_id, connections in self.active_connections.items():
            for websocket in connections:
                await websocket.close(code=1001, reason="Server shutdown")
        self.active_connections.clear()
        
        if self.redis_client:
            await self.redis_client.close()

    async def _subscribe_to_notifications(self):
        try:
            pubsub = self.redis_client.pubsub()
            await pubsub.subscribe("notifications")
            
            async for message in pubsub.listen():
                if message["type"] == "message":
                    try:
                        data = json.loads(message["data"])
                        user_id = data.get("user_id")
                        if user_id and user_id in self.active_connections:
                            await self._send_to_user(user_id, data)
                    except json.JSONDecodeError:
                        pass
        except Exception as e:
            print(f"PubSub error: {e}")

    async def connect(self, user_id: int, websocket: WebSocket):
        await websocket.accept()
        if user_id not in self.active_connections:
            self.active_connections[user_id] = set()
        self.active_connections[user_id].add(websocket)

    def disconnect(self, user_id: int, websocket: WebSocket):
        if user_id in self.active_connections:
            self.active_connections[user_id].discard(websocket)
            if not self.active_connections[user_id]:
                del self.active_connections[user_id]

    async def _send_to_user(self, user_id: int, message: dict):
        if user_id in self.active_connections:
            dead_connections = set()
            for connection in self.active_connections[user_id]:
                try:
                    await connection.send_json(message)
                except (WebSocketDisconnect, RuntimeError):
                    dead_connections.add(connection)
            
            for connection in dead_connections:
                self.disconnect(user_id, connection)

    async def send_notification(self, user_id: int, notification: dict):
        if self.redis_client:
            notification["user_id"] = user_id
            await self.redis_client.publish(
                "notifications",
                json.dumps(notification, ensure_ascii=False)
            )

    async def broadcast(self, message: dict):
        for user_id in list(self.active_connections.keys()):
            await self._send_to_user(user_id, message)


ws_manager = WebSocketManager()
