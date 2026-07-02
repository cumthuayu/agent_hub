import logging
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from app.services.notification import ws_register, ws_unregister

logger = logging.getLogger(__name__)
router = APIRouter()


@router.websocket("/ws/live")
async def live_feed(ws: WebSocket):
    await ws.accept()
    ws_register(ws)
    logger.info("WebSocket client connected")
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        ws_unregister(ws)
        logger.info("WebSocket client disconnected")
