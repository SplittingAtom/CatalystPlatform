from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from ..auth import CatalystUser, require_user

router = APIRouter()


@router.get("/events/stream")
async def event_stream(request: Request, from_start: bool = False, once: bool = False,
                       user: CatalystUser = Depends(require_user)):
    frames = request.app.state.events.sse_frames(from_start=from_start, once=once)
    return StreamingResponse(
        frames,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
