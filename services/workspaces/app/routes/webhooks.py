import hashlib
import hmac
import json
import logging

from fastapi import APIRouter, HTTPException, Request

logger = logging.getLogger(__name__)
router = APIRouter()


def _verify_signature(secret: str, body: bytes, signature: str) -> bool:
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


@router.post("/webhooks/forgejo", status_code=202)
async def receive_forgejo_webhook(request: Request):
    body = await request.body()
    secret = request.app.state.settings.forge_webhook_secret
    if secret:
        signature = (request.headers.get("X-Forgejo-Signature")
                     or request.headers.get("X-Gitea-Signature") or "")
        if not _verify_signature(secret, body, signature):
            raise HTTPException(status_code=401, detail="bad webhook signature")
    else:
        logger.warning("FORGE_WEBHOOK_SECRET not set — accepting unsigned webhook")

    event = (request.headers.get("X-Forgejo-Event")
             or request.headers.get("X-Gitea-Event") or "unknown")
    delivery = (request.headers.get("X-Forgejo-Delivery")
                or request.headers.get("X-Gitea-Delivery") or "")
    try:
        payload = json.loads(body or b"{}")
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="invalid JSON payload")

    entry_id = await request.app.state.events.publish(event, delivery, payload)
    return {"queued": entry_id}
